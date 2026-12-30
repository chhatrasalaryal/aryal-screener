# Aryal Screener

Every NSE stock (main board and SME), checked every evening. A static site on GitHub Pages, with free data and no server.

**Live:** https://chhatrasalaryal.github.io/aryal-screener/

| Page | What it does |
|---|---|
| [Live alerts](https://chhatrasalaryal.github.io/aryal-screener/live/) | Every NSE stock through the day: market map, alerts and a stock list, each with its own filters |
| Today | Market mood 0-100, what the last two weeks suggest, new highs, industries, your stocks' filings |
| Scanner | 27 ready-made screens in 5 groups, 23 filters, table or chart view, saved screens, CSV and TradingView copy |
| Market outlook, Sectors | Weekly new highs minus lows, Nifty 18-month speed, small caps, macro; industry map |
| Company page | Chart, which checks pass and fail, numbers, peers, filings, transcripts, your plan and position size |
| ESM radar, Lock-ins, IPOs | Who is under surveillance or may be next, when early investors can sell, IPOs and SEBI drafts |
| Watchlist, Holdings, Journal | Kept only in your browser. Tradebook upload, first-in-first-out matching, cost of each mistake |
| Alerts | Telegram, from GitHub Actions |

## How it runs
- `update.yml`: 16:49 and 21:11 IST on weekdays, 07:53 IST as a safety net. Builds everything and publishes to the `gh-pages` branch as one commit, so the repo stays small.
- `site.yml`: publishes page changes with the last data.
- `alerts.yml`: about every 15 minutes in market hours. Needs the secrets that the Alerts page saves.
- `live.yml`: starts before 9:15 IST and reads free Yahoo prices until the close (`live/run.py`, `live/engine.py`). It publishes once a minute to the `live` branch, which `docs/live/` reads. If GitHub starts it late, the page says so. Run it by hand from the Actions tab if needed. With the secrets `UPSTOX_TOKEN` (a read-only Analytics Token, renewed yearly) and `LIVE_PASSCODE` (12 characters or more) prices come from Upstox and the published files are locked with the passcode.
- Screen rules: `scripts/screens.py`. Their past results are measured by `replay()` in the same file.
- Try it offline: `python scripts/build.py --sample`, then `cd docs && python -m http.server`.

For study only. Not investment advice.
