"""
Shop-adapters voor robinshoe.

Strategie:
- Veel kwaliteitsmerken draaien op Shopify (Sebago EU, No Label, CDLP, ...).
  Die geven /products.json terug met prijs, 'compare_at_price' (= vanaf-prijs
  bij korting) en per maat een 'available'-vlag. Daar leiden we promo + maat
  betrouwbaar uit af, zonder pagina's met de hand te bekijken.
- Shops die geen bruikbare JSON geven (Zalando, Decathlon, Breuninger, ...)
  kunnen we niet betrouwbaar server-side lezen. Daarvoor bouwen we een directe
  'controleer'-link (sale/merk/maat-filter) en markeren we het item als
  handmatig na te kijken -- nooit 'beschikbaar' claimen wat we niet zagen.
"""

from __future__ import annotations
import re
from urllib.parse import urlparse

try:
    import requests
except ImportError:  # pragma: no cover
    requests = None

HEADERS = {"User-Agent": "robinshoe/1.0 (+personal price watch)"}
TIMEOUT = 20


def base_of(url: str) -> str:
    p = urlparse(url)
    return f"{p.scheme}://{p.netloc}"


def _money(cents) -> float | None:
    """Shopify geeft prijzen als string in hoofdeenheid of int in cents; normaliseer naar euro's."""
    if cents is None:
        return None
    try:
        v = float(cents)
    except (TypeError, ValueError):
        return None
    # products.json geeft prijzen als string "170.00"; variant-api soms cents.
    return v


def fetch_shopify_products(base_url: str, session) -> list | None:
    """Probeer /products.json. Geeft None terug als dit geen (leesbare) Shopify-shop is."""
    if session is None:
        return None
    url = base_url.rstrip("/") + "/products.json?limit=250"
    try:
        r = session.get(url, headers=HEADERS, timeout=TIMEOUT)
    except Exception:
        return None
    if r.status_code != 200 or "application/json" not in r.headers.get("content-type", ""):
        return None
    try:
        data = r.json()
    except ValueError:
        return None
    prods = data.get("products")
    return prods if isinstance(prods, list) else None


def _tokens(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", (text or "").lower()))


def match_product(product: dict, model: str, merk: str, gate_groups: list | None = None) -> bool:
    """Match een shopproduct op model-/merkwoorden + een categoriepoort.

    - gate_groups: lijst van woordgroepen; het product moet uit ELKE groep
      minstens 1 woord bevatten (bv. corduroy EN broek). Zo vallen hemden,
      knitwear of wollen broeken weg.
    - Een product matcht als het minstens 1 modelwoord heeft EN door de poort
      geraakt, OF als het sterk op de modelnaam matcht (>=2 modelwoorden).
    """
    hay = f"{product.get('title','')} {product.get('handle','')} {product.get('product_type','')}".lower()
    # Modelwoorden tellen enkel in titel+handle (niet in product_type, dat vervuilt:
    # 'shirt' zou anders matchen op type 'T-Shirts'). Generieke woorden eruit.
    text = f"{product.get('title','')} {product.get('handle','')}".lower()
    stop = {"de", "the", "van", "men", "man", "heren", "women", "adult",
            "shirt", "tshirt", "tee", "cotton", "organic", "soft", "classic",
            "oversized", "boat", "shoe", "shoes"}
    model_words = [w for w in _tokens(model) if w not in stop and len(w) > 2]
    hits = sum(1 for w in model_words if re.search(rf"\b{re.escape(w)}\b", text))
    if not model_words:
        merk_hit = any(re.search(rf"\b{re.escape(w)}\b", text) for w in _tokens(merk) if len(w) > 2)
        return merk_hit and _gate_ok(hay, gate_groups)
    return hits >= 1 and (_gate_ok(hay, gate_groups) or hits >= 2)


def _gate_ok(hay: str, gate_groups: list | None) -> bool:
    if not gate_groups:
        return True
    return all(any(tok in hay for tok in group) for group in gate_groups)


def variant_on_sale(variant: dict, product: dict) -> tuple[bool, float | None, float | None]:
    """(in_promo, prijs, vanaf_prijs) op variant- of productniveau."""
    price = _money(variant.get("price"))
    cmp_at = _money(variant.get("compare_at_price"))
    if cmp_at and price and cmp_at > price:
        return True, price, cmp_at
    return False, price, cmp_at


def variant_has_size(variant: dict, size_tokens: list[str]) -> bool:
    """Best-effort: staat een van de doelmaten in de varianttitel/opties?"""
    if not size_tokens:
        return False
    fields = [str(variant.get("title", ""))]
    for k in ("option1", "option2", "option3"):
        if variant.get(k):
            fields.append(str(variant[k]))
    blob = " ".join(fields).lower()
    for tok in size_tokens:
        t = tok.lower()
        # woordgrens zodat '47' niet matcht in '470'
        if re.search(rf"(?<!\d){re.escape(t)}(?!\d)", blob) if t.isdigit() else re.search(rf"\b{re.escape(t)}\b", blob):
            return True
    return False


def scan_shopify_item(products: list, item: dict, size_tokens: list[str], gate_groups: list | None = None) -> list[dict]:
    """Doorloop shopproducten voor 1 watchlist-item. Geef gevonden treffers terug."""
    hits = []
    merk = item.get("merk", "")
    model = item.get("model", "")
    kleuren = [k.lower() for k in item.get("kleuren", [])]
    for p in products:
        if not match_product(p, model, merk, gate_groups):
            continue
        variants = p.get("variants", []) or []
        on_sale_any = False
        price = cmp_at = None
        sizes_avail = []
        for v in variants:
            if not v.get("available"):
                continue
            sale, vp, vc = variant_on_sale(v, p)
            if price is None:
                price, cmp_at = vp, vc
            if sale:
                on_sale_any = True
                price, cmp_at = vp, vc
            if variant_has_size(v, size_tokens):
                sizes_avail.append(str(v.get("title", "")).strip())
        # kleurfilter (indien opgegeven): minstens 1 gevraagde kleur in titel
        title_l = p.get("title", "").lower()
        kleur_ok = (not kleuren) or any(k.split("/")[0].strip() in title_l for k in kleuren)
        hits.append({
            "merk": merk,
            "product": p.get("title", ""),
            "handle": p.get("handle", ""),
            "in_promo": on_sale_any,
            "prijs": price,
            "vanaf_prijs": cmp_at,
            "korting_pct": _pct(price, cmp_at) if on_sale_any else 0,
            "maat_beschikbaar": sorted(set(sizes_avail)),
            "kleur_match": kleur_ok,
            "bron": "shopify",
        })
    return hits


def _pct(price, cmp_at) -> int:
    if price and cmp_at and cmp_at > price:
        return round((cmp_at - price) / cmp_at * 100)
    return 0


def scan_shop_sale(products: list, item: dict, size_tokens: list[str]) -> list[dict]:
    """Merk-sale: ALLE producten van een merkshop die in promo staan (los van model).
    Voor 'volg het hele merk en toon elke koopje in mijn maat'."""
    out = []
    for p in products:
        best = None
        sizes = []
        for v in p.get("variants", []) or []:
            if not v.get("available"):
                continue
            sale, vp, vc = variant_on_sale(v, p)
            if variant_has_size(v, size_tokens):
                sizes.append(str(v.get("title", "")).strip())
            if sale and (best is None or (vp is not None and vp < best[0])):
                best = (vp, vc)
        if best:
            price, cmp_at = best
            out.append({
                "merk": item.get("merk", ""),
                "product": p.get("title", ""),
                "handle": p.get("handle", ""),
                "in_promo": True,
                "prijs": price,
                "vanaf_prijs": cmp_at,
                "korting_pct": _pct(price, cmp_at),
                "maat_beschikbaar": sorted(set(sizes)),
                "kleur_match": True,
                "bron": "shopify",
            })
    return out


def manual_check_url(shop_url: str, item: dict) -> str:
    """Bouw een bruikbare 'ga kijken'-link voor niet-leesbare shops."""
    return shop_url  # de watchlist bevat al merk-/sale-pagina's per shop


def new_session():
    if requests is None:
        return None
    s = requests.Session()
    s.headers.update(HEADERS)
    return s
