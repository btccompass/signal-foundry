# Signal Foundry

A daily answer for Bitcoin: long, short or in cash.

**The main plan** (since 28 December 2026): long when the daily close is above its 50-day average and at least one of four money checks helps; short when it is below and none helps; otherwise cash. No short while 10 or more of the 17 indicators say cheap, and no long once the cycle plan has sold half or is short. Size is 40% divided by the 30-day yearly volatility, between 25% and 200%.
The money checks (broad dollar, central bank money, financial conditions, 2-year yield) are decided once a week at the Sunday close, from figures already published.

**On test beside it:** the same plan never above 100% of the money, and the bounce buy. The bounce buy is for the climb after a deep short: when a short ends more than 15% under the 50-day average, buy once a day closes above the 10-day average, up to 100%. Sell at the 50-day average, 10% under the entry, after 90 days, or when the main plan trades.

**The tuned plan, also on test:** the main plan with the bounce buy, where a long is cut when volatility rises but never added to. A second version makes every main plan trade 1.5 times bigger, up to 200%.

**Bigger sizes, an option shown beside the main plan:** the same entries and exits at 1.5, 2 and 3 times the size, up to 200%, 400% and 400%. A long is only ever cut, and since 30 December 2026 a cut can never turn out to be a purchase. The worst falls and the distance to liquidation were tested once with daily highs and lows, to 29 December 2026 (`SIZES` in `engine/swing.py`). They change no signal and have no live account.

**When it acts:** the day closes at midnight UTC. A scheduled run that starts from 23:15 UTC waits for the close, so cash answers are final minutes later. A long or short also needs the day's 17 indicators, which arrive about an hour after the close. If they do not come, it goes on without them from 12:00 UTC. GitHub starts scheduled runs late, so two are asked for every hour.

**The cycle plan** (the main plan until 28 December 2026): buy when 10 or more indicators say cheap, hold or keep buying monthly through weak patches, sell half when the market runs very hot and then breaks its 50-day average (bought back when daily RSI is oversold), sell in the last quarter of the top year (2013, 2017, 2021, 2025, 2029). After the sell, once a cycle, it shorts with a quarter of the cash when price closes below its 100-day average, and closes the short when it buys again.

- `index.html`: the page
- `assets/graph.js`: zoom, full screen, candles and finer prices for the graphs, on top of TradingView's Lightweight Charts (`assets/lightweight-charts.js`, Apache 2.0)
- `run.py`, `engine/`: the hourly job. `engine/swing.py` holds the main plan, `engine/plan.py` the cycle plan, `engine/safety.py` the early exit that is on test
- `data/main.json`: the main plan today. `data/main_log.csv`: its live record, one line a day, never rewritten
- `data/history/money_weeks.csv`: each week's money checks, written once. Rows marked `rebuilt` come from past data, rows marked `live` were written at the time
- `data/money_inputs.json`: the last year of every money figure, kept in case a source is down
- `data/plan.json`: the cycle plan today. `data/plan_log.csv`: the live record, one line a day, never rewritten
- `trader.py`: the live test. Paper accounts that follow the plans by themselves at real prices. `data/paper.json` is the record; `data/paper_trades.csv` and `data/paper_log.csv` are copies of it. No real money
- `practice.py`: runs `mexc/mexc_bot.py` with pretend money ($1,000 and $100) in every update, and a daily drill. `data/mexc/` is the record. No keys, no real orders. Never put `keys.json` in this repository
- `tools/next_trade.py`: prints how far the swing plan is from its next trade. It changes nothing
- `engine/brief.py`: the daily summary. `data/brief.json` is its output
- `data/latest.json`: market readings. `data/snapshots/`: every past day, kept as it was
- `data/forecasts.json`: the forecast scoreboard. Add forecasts here; do not edit old ones
- `research/library.json`: analyst profiles and tested claims, with sources
- `drafts/`: posts for review. Nothing is posted automatically

Compass votes come from the BTC Compass repository. If it stops, this page says so.
Forecasts and research are still collected here but are not shown.

Research, not financial advice. Price and on-chain history to 23 May 2026 comes from Coin Metrics community data. Check its licence before any commercial use.
