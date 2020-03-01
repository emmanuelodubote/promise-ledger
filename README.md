# Promise Ledger

Power BI Project (PBIP: TMDL semantic model, PBIR report) for a fictional consumer lender's 2020 collections book: overdue balances, roll rates, vintages, and payment promises kept or broken. A Python mirror computes every DAX measure and is tested against the answer key. Synthetic data.

Part of Emmanuel Odubote's finance portfolio.

## Run

```bash
uv run python export.py           # generates data and the PBIP project
uv run pytest
```

Validated structurally; open in Power BI Desktop and set the DataFolder parameter once before refreshing.
