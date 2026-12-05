# Đạt Cà Phê — Gia Lai Coffee Companion

A small, single-page web app for Đạt Cà Phê (Pleiku, Gia Lai, Vietnam) — a coffee page about Gia Lai robusta.

What it does:

1. **Gia Lai robusta price tracker** — shows the latest reported Gia Lai robusta price, with a dated history table.
2. **Phin brewing timer** — step-by-step stages (bloom, slow drip, finish) for a standard phin: 25 g coffee, ~100 ml hot water, about 5 minutes.
3. **Roast guide** — light / medium / dark robusta, plus a note on Culi peaberry (a single round bean — no flat side, no centre crease).

No build step, no dependencies, no tracking, no API keys. Vanilla HTML/CSS/JS, mobile-friendly, Vietnamese + English labels.

## How to run it

Just open `index.html` in a browser — or serve the folder with any static server, for example:

```bash
python3 -m http.server 8000
# then open http://localhost:8000
```

> Note: the price is loaded from `data/prices.json` with `fetch`. Opening the file directly (`file://`) works in most browsers, but if the price shows "—", use the local server above.

## How to update prices

Edit `data/prices.json` and add a new entry at the end of the `prices` list:

```json
{ "date": "2026-12-05", "price_vnd_per_kg": 73500, "note": "Gia Lai price reported on Dec 5, 2026." }
```

Rules: only add prices that were actually reported, with their real date. Do not invent a price or a date. The app always shows the most recent entry as the current price.

The only price in the file at launch is the one Dat reported:

- **Dec 2, 2026 — 73,400 đ/kg** (Gia Lai robusta)

## Files

- `index.html` — the whole page
- `styles.css` — styling
- `app.js` — price loading + phin timer
- `data/prices.json` — editable price history
- `README.md`, `LICENSE` (MIT), `.gitignore`

## License

MIT — see `LICENSE`.
