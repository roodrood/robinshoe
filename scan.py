#!/usr/bin/env python3
"""
robinshoe -- wekelijkse check van de persoonlijke shoppinglijst (watchlist.json)
tegen de opgegeven webshops.

Wat het doet
------------
- Leest watchlist.json.
- Voor elke shop die als Shopify leesbaar is (products.json): haalt prijs,
  vanaf-prijs (compare_at_price) en maat-beschikbaarheid rechtstreeks uit de
  shopdata. Promo = vanaf-prijs hoger dan huidige prijs.
- Voor de overige shops: geeft een directe 'controleer'-link en markeert het
  item als handmatig na te kijken (geen beschikbaarheid verzinnen).
- Schrijft report.html (overzicht) en data/snapshot.json (voor prijsvergelijk
  volgende keer).

Gebruik
-------
    python scan.py            # lokaal, zoals Wijnradar op je PC
GitHub Actions draait dit ook wekelijks (zie .github/workflows/weekly.yml).

BELANGRIJK: dit claimt nooit 'beschikbaar' of 'in promo' voor shops die het
niet echt kon lezen -- die krijgen het label 'handmatig checken'.
"""

from __future__ import annotations
import json
import os
import datetime as dt
from pathlib import Path

import shops

ROOT = Path(__file__).parent
WATCHLIST = ROOT / "watchlist.json"
SNAPSHOT = ROOT / "data" / "snapshot.json"
REPORT = ROOT / "report.html"

# ---- OBI-huisstijl ----------------------------------------------------------
PALETTE = ["#aacdc8", "#505050", "#ffc27b", "#506d85", "#d7b9e4"]

# Categoriepoort: product moet uit ELKE groep minstens 1 woord bevatten.
GATES = {
    "bootschoenen": [["boat", "docksides", "dockside", "moccasin", "mocassin", "deck"]],
    "corduroy-broeken": [
        ["corduroy", "cord", "velours", "ribfluweel", "ribcord", "cotele", "cotelé"],
        ["broek", "trouser", "pant", "pantalon", "chino", "jean"],
    ],
    "heavyweight-tshirts": [["tee", "t-shirt", "tshirt"]],
    "truien-wol": [["sweater", "trui", "maglia", "girocollo", "crewneck", "knit", "pullover",
                     "jumper", "rib", "boatbuilder", "lambswool", "maglione"]],
    "jas-car-coat-boggi-stijl": [["coat", "jas", "mantel", "parka", "jacket", "overcoat", " car"]],
    "kousen": [["sock", "sok", "kous"]],
}


def size_tokens_for(cat: dict) -> list[str]:
    """Leid doelmaat-tokens af uit de categorie, best-effort per type."""
    toks: list[str] = []
    if cat.get("maat_tokens"):
        return [str(x) for x in cat["maat_tokens"]]
    if "maat_eu" in cat:
        toks += [str(x) for x in cat["maat_eu"]]
    maat = cat.get("maat")
    if isinstance(maat, dict):
        for k in ("waist", "it_equiv"):
            if maat.get(k) is not None:
                toks.append(str(maat[k]))
    elif isinstance(maat, str):
        # bv. "L / IT 52" of "43-46"
        import re
        toks += re.findall(r"[A-Za-z0-9]+", maat)
    return [t for t in toks if t.lower() not in {"it", "l"} or t == "L"]


def run():
    watchlist = json.loads(WATCHLIST.read_text(encoding="utf-8"))
    session = shops.new_session()
    prev = {}
    if SNAPSHOT.exists():
        try:
            prev = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
        except ValueError:
            prev = {}

    shopify_cache: dict[str, list | None] = {}
    results = []   # per (categorie, item): treffers + handmatige links
    snapshot = {}

    for cat in watchlist["categories"]:
        size_tokens = size_tokens_for(cat)
        gate_groups = GATES.get(cat["categorie"])
        for item in cat["items"]:
            entry = {
                "categorie": cat["categorie"],
                "merk": item.get("merk", ""),
                "model": item.get("model", ""),
                "alleen_in_promo": item.get("alleen_in_promo", True),
                "promo_hits": [],
                "manueel": [],
            }
            for shop_url in item.get("shops", []):
                base = shops.base_of(shop_url)
                if base not in shopify_cache:
                    shopify_cache[base] = shops.fetch_shopify_products(base, session)
                products = shopify_cache[base]
                if products is None:
                    entry["manueel"].append(shop_url)
                    continue
                seen = set()
                if cat["categorie"] == "merken":
                    found = shops.scan_shop_sale(products, item, size_tokens)
                else:
                    found = shops.scan_shopify_item(products, item, size_tokens, gate_groups)
                for hit in found:
                    key = f"{base}|{hit['handle']}"
                    snapshot[key] = {"prijs": hit["prijs"], "vanaf": hit["vanaf_prijs"]}
                    hit["shop"] = base
                    hit["url"] = f"{base}/products/{hit['handle']}" if hit.get("handle") else base
                    hit["was_cheaper_before"] = (
                        key in prev and prev[key].get("prijs") is not None
                        and hit["prijs"] is not None and hit["prijs"] < prev[key]["prijs"]
                    )
                    # ontdubbel identieke treffers (zelfde product + prijs)
                    dedup = (hit["product"], hit["prijs"], hit["in_promo"])
                    if dedup in seen:
                        continue
                    seen.add(dedup)
                    # alleen tonen als promo, of (bij melden-altijd) sowieso
                    if hit["in_promo"] or not entry["alleen_in_promo"]:
                        entry["promo_hits"].append(hit)
            # sorteer op grootste korting eerst; merk-sale cappen
            entry["promo_hits"].sort(key=lambda h: h.get("korting_pct", 0), reverse=True)
            if cat["categorie"] == "merken":
                entry["promo_hits"] = entry["promo_hits"][:15]
            results.append(entry)

    SNAPSHOT.parent.mkdir(exist_ok=True)
    SNAPSHOT.write_text(json.dumps(snapshot, indent=2, ensure_ascii=False), encoding="utf-8")
    write_report(results, watchlist)
    # console-samenvatting
    deals = [e for e in results if e["promo_hits"]]
    print(f"[robinshoe] {dt.date.today()}  {len(deals)} item(s) met treffer, "
          f"{sum(len(e['manueel']) for e in results)} handmatige checks.")
    for e in deals:
        for h in e["promo_hits"]:
            tag = "PROMO" if h["in_promo"] else "info"
            korting = f" -{h['korting_pct']}%" if h.get("korting_pct") else ""
            print(f"  [{tag}{korting}] {e['merk']} — {h['product']} — "
                  f"{h['prijs']}{' (was '+str(h['vanaf_prijs'])+')' if h['in_promo'] else ''} "
                  f"maat:{','.join(h['maat_beschikbaar']) or '?'}  {h['url']}")
    return results


def write_report(results, watchlist):
    today = dt.date.today().strftime("%d-%m-%Y")
    shops_followed = sorted({shops.base_of(u).replace("https://", "")
                             for c in watchlist["categories"] for it in c["items"] for u in it.get("shops", [])})
    rows = []
    for e in results:
        if not e["promo_hits"] and not e["manueel"]:
            continue
        hit_html = ""
        for h in e["promo_hits"]:
            lbl = f"-{h['korting_pct']}%" if h.get("korting_pct") else "PROMO"
            badge = (f'<span style="background:#aacdc8;color:#1d3b36;padding:2px 7px;border-radius:999px;font-size:.7rem;font-weight:700">{lbl}</span>'
                     if h["in_promo"] else
                     '<span style="background:#f0f0f0;color:#555;padding:2px 7px;border-radius:999px;font-size:.7rem">info</span>')
            prijs = f"€{h['prijs']:.0f}" if h["prijs"] else "?"
            was = f' <s style="color:#999">€{h["vanaf_prijs"]:.0f}</s>' if h["in_promo"] and h["vanaf_prijs"] else ""
            maat = ", ".join(h["maat_beschikbaar"]) or "maat onzeker — checken"
            hit_html += (f'<div class="hit">{badge} <a href="{h["url"]}"><b>{h["product"]}</b></a>{was} — <b>{prijs}</b>'
                         f'<br><span class="s">maat: {maat} · {h["shop"].replace("https://","")}</span></div>')
        man = ""
        if e["manueel"]:
            links = " · ".join(f'<a href="{u}">{shops.base_of(u).replace("https://","")}</a>' for u in e["manueel"])
            man = f'<div class="man">handmatig checken: {links}</div>'
        rows.append(f'<div class="row"><div class="lbl"><b>{e["merk"]}</b> <span class="s">· {e["model"]} · {e["categorie"]}</span></div>{hit_html}{man}</div>')

    html = f"""<!DOCTYPE html><html lang="nl"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>robinshoe — wekelijkse scan</title>
<style>
 body{{margin:0;background:#fff;color:#2b2b2b;font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Arial,sans-serif;line-height:1.45}}
 .wrap{{max-width:820px;margin:0 auto;padding:26px 20px 60px}}
 h1{{font-size:1.4rem;margin:0 0 2px}} .sub{{color:#6b6b6b;font-size:.85rem;margin:0 0 18px}}
 .disc{{border:1px solid #ffd2a6;background:#fff6ea;color:#7a4a12;border-radius:10px;padding:12px 14px;font-size:.84rem;margin-bottom:20px}}
 .row{{border-top:1px solid #ececec;padding:12px 0}} .lbl{{margin-bottom:6px}}
 .s{{color:#6b6b6b;font-size:.82rem}} .hit{{font-size:.9rem;margin:5px 0}}
 .man{{font-size:.82rem;color:#6b6b6b;margin-top:4px}}
 a{{color:#506d85;text-decoration:none}} a:hover{{text-decoration:underline}}
 .shops{{margin-top:26px;border-top:1px solid #ececec;padding-top:14px;font-size:.82rem;color:#6b6b6b;line-height:1.9}}
</style></head><body><div class="wrap">
 <h1>robinshoe — wekelijkse scan</h1>
 <p class="sub">Laatste run: {today}</p>
 <div class="disc"><b>Hoe lezen:</b> <b>PROMO</b> = prijs én korting rechtstreeks uit de shopdata (Shopify-shops).
 <b>handmatig checken</b> = shop die niet server-side leesbaar is (Zalando, Decathlon, ...) — klik de link en kijk zelf.
 Geen PROMO-regel = op dit moment geen korting gezien.</div>
 {''.join(rows) if rows else '<p class="s">Geen treffers deze run.</p>'}
 <div class="shops"><b>Gescande shops:</b> {' · '.join(shops_followed)}</div>
</div></body></html>"""
    REPORT.write_text(html, encoding="utf-8")


if __name__ == "__main__":
    run()
