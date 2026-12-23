# Estimating a Football Recruitment Index

Which players do clubs working with Jamestown Analytics sign, and when do they sign them? This independent study uses Transfermarkt data from 48 leagues to estimate a recruitment index from two quantities updated match by match: playing time for the player's age, and the team's goal difference while he is on the pitch. It draws on the *Jamestown index* by Football Insights.

![Under-23 signings of the Jamestown network and of other clubs on the plane of the two metrics](viz/3_03_network_signings_under_23.png)

**43.6% of Brighton and Union Saint-Gilloise signings** ranked in the top 10% of their league and position group in the month of transfer, compared with **22.5%** for other clubs in the same competitions and seasons.

## Explore

Download the repository and open [index.html](index.html) in a browser. The offline explorer covers 23,650 outfield players as of 16 December 2026. Search by player or club, filter by league or position, and use **Under 23**. Select a player for two years of monthly rankings. **1×** marks the median of the same league, date, and position.

## Notebooks

| notebook | content |
|---|---|
| [`00-data_collection`](notebooks/00-data_collection.ipynb) | leagues, rosters, career match logs, and transfers |
| [`01-match_by_match_states`](notebooks/01-match_by_match_states.ipynb) | age references, player states, and league strength |
| [`02-network_signings`](notebooks/02-network_signings.ipynb) | signings of the network clubs and of the comparison clubs |
| [`03-jamestown_index`](notebooks/03-jamestown_index.ipynb) | the index, its tests, and the figures in [`viz/`](viz/) |
| [`04-when_the_network_signs`](notebooks/04-when_the_network_signs.ipynb) | the moment of each signing in the player's trajectory |

The notebooks folder also holds their Python helpers, `html/` the files of the explorer, and `data/` the tables created by the notebooks, which are not versioned.

## Running

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

Run the notebooks in order, then `python notebooks/export_explorer.py` to refresh the explorer. Collecting the data takes hours and is done with `python notebooks/run_collection.py`. Notebook 00 imports a local cache from `../football-transfer-fee-bayesian/data/raw/` when it exists.
