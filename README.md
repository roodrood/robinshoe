# robinshoe

Wekelijkse check van mijn persoonlijke shoppinglijst tegen webshops — kwaliteit aan promo, in mijn maat.

## Bestanden
- `watchlist.json` — wat ik zoek: merk, model, materiaal, kleuren, maat, shops, en of enkel bij promo gemeld moet worden (`alleen_in_promo`).
- `scan.py` — leest de watchlist, haalt prijs + promo + maat uit de shopdata waar dat kan, schrijft `report.html`.
- `shops.py` — de shop-adapters (Shopify-lezer + handmatige fallback).
- `report.html` — overzicht van de laatste run (open in je browser).
- `data/snapshot.json` — vorige prijzen, om dalingen te zien.

## Hoe het leest
- **Shopify-shops** (Sebago EU, No Label, CDLP, …) geven `products.json` met prijs, vanaf-prijs en maat-beschikbaarheid. Daaruit leidt de scan **promo + maat betrouwbaar** af.
- **Andere shops** (Zalando, Decathlon, Breuninger, …) zijn niet server-side leesbaar. Die krijgen een **directe 'handmatig checken'-link** — er wordt nooit beschikbaarheid verzonnen.

## Draaien
Lokaal (zoals Wijnradar op de PC):
```
pip install -r requirements.txt
python scan.py
```
Automatisch: de GitHub Action (`.github/workflows/weekly.yml`) draait elke maandag en commit een verse `report.html`. Handmatig starten kan via de **Actions**-tab → *Run workflow*.

> Let op: sommige shops blokkeren cloud-IP's. Shopify-`products.json` werkt doorgaans overal; voor de 'handmatige' shops is de Action sowieso enkel een linklijst. Wil je die ook automatisch gelezen? Dan draaien we de scan lokaal op de PC (zoals Wijnradar).
