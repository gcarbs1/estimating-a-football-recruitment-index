# Estimating a Football Recruitment Index

This independent study examines which players clubs working with Jamestown Analytics sign and when they sign them. It uses Transfermarkt data from 48 leagues and draws on the *Jamestown index* by Football Insights.

**43.6% of Brighton and Union Saint-Gilloise signings** ranked in the top 10% of their league and position group in the month of transfer, compared with **22.5%** for other clubs in the same competitions and seasons.

## Explore the rankings

Clone or download the repository and open [index.html](index.html) in a browser. The explorer works offline and covers 23,650 outfield players as of 16 December 2026.

- Search by player or club, filter by league or position, or check **Under 23**.
- Select a player to compare two years of monthly rankings. Drag across the map to filter results and export them as CSV.

The model combines age-adjusted playing time and on-pitch goal difference. The explorer shows model odds relative to the median for the same league, date and position (`times_median`). **1×** marks the median. The [study](notebooks/03-jamestown_index.ipynb) uses cross-fitted percentiles to evaluate signings.

## Reproduce the study

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

Run [notebooks 00–04](notebooks/) in order. Notebook 00 collects the data and reuses the cache in `../football-transfer-fee-bayesian/data/raw/` if available. [Notebook 03](notebooks/03-jamestown_index.ipynb) generates the under-23 signings chart and eight league tables with 15 players each in [viz/](viz/). Then run `python src/export_explorer.py` to refresh the explorer.

[Figures](viz/) · [Source code](src/) · [Font licenses](web/fonts/)
