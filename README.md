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
- `live.yml`: starts before 9:15 IST and reads free Yahoo prices until the close (`live/run.py`, `live/engine.py`). It publishes once a minute to the `live` branch, which `docs/live/` reads. GitHub often starts scheduled runs hours late, so there is a start every 20 minutes from 03:33 IST: the first waits for the market, the others see it and stop, and a run starts its own successor before its time is up. If GitHub starts it late, the page says so. Run it by hand from the Actions tab if needed. With the secrets `UPSTOX_TOKEN` (a read-only Analytics Token, renewed yearly) and `LIVE_PASSCODE` (12 characters or more) prices come from Upstox and the published files are locked with the passcode.
- `rules.yml`: every two hours outside the market, `live/run.py rules` stores alert rules you sent to your Telegram bot from the live page. During the market the live run does it every minute (`live/rules.py`).
- `pastdays.yml`: after each nightly update, `live/pastdays.py` works out every rule condition for the last 40 market days and puts `past.bin` on the `tests` branch. The page uses it for **Test on past days**. The conditions themselves are in `live/measure.py` and `live/rules.py`.
- `live/news.py`: during market hours, headlines (Google News) and important NSE filings for moving stocks. They show under each alert and on top of each stock's chart page.
- Screen rules: `scripts/screens.py`. Their past results are measured by `replay()` in the same file.
- Try it offline: `python scripts/build.py --sample`, then `cd docs && python -m http.server`.

For study only. Not investment advice.

## Run your own copy
Your copy, your GitHub account, your own keys. Everything stays free.
1. Sign in to GitHub, open this page and click **Fork**, then **Create fork**.
2. In your copy, open **Actions** and click the green button to allow workflows. On the left open **Update data** and click **Enable workflow**, then do the same for **Live prices** and **Publish page changes**.
3. Still in **Update data**, click **Run workflow**. The first run takes 15 to 30 minutes.
4. Open **Settings > Pages**. Under Branch choose `gh-pages` and `/ (root)`, then **Save**.
5. Your site is at `https://YOUR-NAME.github.io/aryal-screener/`. Prices come from Yahoo.

For Upstox prices, open **Settings > Secrets and variables > Actions > New repository secret** and add two: `UPSTOX_TOKEN` (in your own Upstox: Apps, Analytics, Generate Token) and `LIVE_PASSCODE` (12 characters or more, you type it once on each device). Never send the token to anyone. The daily runs use Yahoo; for Upstox, start **Live prices** by hand with source `upstox`.
