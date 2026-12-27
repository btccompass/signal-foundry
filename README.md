# Signal Foundry

A daily macro view of Bitcoin: where it is in the four-year cycle, and what the plan does.

**The plan:** buy when BTC Compass has 10 or more buy votes, hold or keep buying monthly through weak patches, sell half when the market runs very hot and then breaks its 50-day average (bought back when daily RSI is oversold), sell in the last quarter of the top year (2013, 2017, 2021, 2025, 2029). After the sell, once a cycle, it shorts with a quarter of the cash when price closes below its 100-day average, and closes the short when it buys again.

- `index.html`: the page
- `run.py`, `engine/`: the daily job. `engine/plan.py` holds the plan's rules
- `data/plan.json`: today's plan. `data/plan_log.csv`: the live record, one line a day, never rewritten
- `trader.py`: the live test. Paper accounts that follow the plan by themselves at real prices. `data/paper.json` is the record; `data/paper_trades.csv` and `data/paper_log.csv` are copies of it. No real money
- `engine/brief.py`: the daily summary. `data/brief.json` is its output
- `data/latest.json`: market readings. `data/snapshots/`: every past day, kept as it was
- `data/forecasts.json`: the forecast scoreboard. Add forecasts here; do not edit old ones
- `research/library.json`: analyst profiles and tested claims, with sources
- `drafts/`: posts for review. Nothing is posted automatically

Compass votes come from the BTC Compass repository. If it stops, this page says so.
The page shows only the plan, the chart, the short, the worst drops and the indicators. Forecasts and research are still collected here but are not shown.

Research, not financial advice. Price and on-chain history to 23 May 2026 comes from Coin Metrics community data. Check its licence before any commercial use.
