# Open Jamestown Index

## Summary

An open index of the players recruited by the clubs that work with Jamestown Analytics, built only from two quantities that any public match sheet gives, inspired by the "Jamestown index" of Football Insights. It answers two questions: **who** the network signs, and **when** in the player's trajectory.

- **Data.** Transfermarkt rosters of 48 domestic leagues (30 from 2014, 18 added from 2017), the career match log of every listed player, the transfer page of every league and the transfer history of every player listed there. No market values and no player profiles. Goalkeepers are collected but used for nothing afterwards: they enter no reference, no state, no ranking and no transfer.
- **Decimal age and league reference.** Ages are decimal (17.0, 17.1, …, 18.0). For every league and decimal age, all seasons give the share of minutes that players of that age get when they are a selection decision, and their on-pitch goal difference per 90.
- **Match-by-match index.** After every league match where a player was a selection decision, his state is updated recursively, each older match keeping 94% of its weight per new decision (half-life of about eleven decisions): **minutes for his age**, the minutes he played over the minutes expected for his age in that league, as in a relative-age index, and **goal difference for his age**, his team's goal difference per 90 while he was on the pitch above the one expected for his age. A prior of five matches replaces any minimum of minutes or window of games, and the state carries across clubs and leagues, so before every match the player has a current value.
- **Monthly sections.** On the first day of every month the active players of each complete league are ranked on the two metrics within league and group. Every outfield player belongs to one group, his main position on Transfermarkt: defenders, midfielders or attackers.
- **Positive-unlabeled learning.** A logistic model learns the weight of the two metrics from the players signed by Brighton and Union Saint-Gilloise, each metric in standard deviations from the players of the same league, month and group (minutes for his age on the log scale), so the model sees how far above his peers a player is. Players never signed are unlabeled, not negatives. The index is the percentile of the model score within league, month and group, cross-fitted so that no signing is scored by a model that saw him; for single players it is also read as a multiple of the median player of the same league and group.
- **Who.** Share of signings at the top of the league of their last match in the month of the transfer, network clubs against the other clubs of the same competitions and seasons, with bootstrap intervals: Brighton and Union, clubs left out of the model, a temporal split (weights from 2019–2022, test on 2023–2026), signings from weaker leagues only, and a capture curve from the top 1% to the top half, always against the plain average of the two metrics.
- **When.** The index after every league decision in the two years before each transfer: whether the player was at the top at the transfer, newly or for more than a year, and how long after the index first put him there he was signed.

## Results

- **Who the network signs.** 44% of the Brighton and Union signings were in the top 10% of the index in their league in the month of the transfer, against 23% of the signings of the other clubs of the same competitions and seasons (difference 12–31 points, 95% interval); 30% against 14% in the top 5%, 12% against 5% in the top 1%, and 60% against 30% for Brighton alone. The plain average of the two metrics gives 40% against 20%. Each metric for his age separates more than the same metric without age: share of minutes 21% against 16%, minutes for his age 38% against 24%.
- **Tests.** With weights learned only from the 2019–2022 signings, 52% against 24% of the 2023–2026 signings; from weaker leagues only, 58% against 34%; Como, left out of the model, 15% against 10%; the clubs that joined in 2024–2026, 16% against 8%.
- **When.** 25% of the Brighton and Union signings had entered the top 10% within the year before the transfer, against 11% of the other clubs' signings; 17% against 11% had been there for more than a year. Among the signings at the top at the transfer, the network signed them a median of 13 months after the index first put them there, the other clubs 19 months after; 35% of the network's against 20% of the others' were signed 6–12 months after that first time.

## Structure

- `notebooks/00-data_collection.ipynb`: imports the cache of `football-transfer-fee-bayesian`, runs the collection and rebuilds the raw tables.
- `notebooks/01-match_by_match_states.ipynb`: coverage, decimal ages, the league and age reference, the state after every match, the monthly sections and Bradley–Terry league strength.
- `notebooks/02-network_signings.ipynb`: the network clubs and their entry dates, their signings since then, the comparison set and the origin of every signing.
- `notebooks/03-jamestown_index.ipynb`: who: the positive-unlabeled model, the index, the tests and the players at the top of the index on 1 December 2026.
- `notebooks/04-when_the_network_signs.ipynb`: when: the index after every match before each transfer, newly at the top or established, lead time and point of the career.
- `src/collect.py`: league catalog, parsers and cached collector; `src/run_collection.py`: order of the collection; `src/jamestown.py`: reference, states, sections, league strength, signings, model and evaluation.
- `data/raw/`: source tables and HTTP cache; `data/processed/`: analytical outputs; both excluded from version control.
- `viz/`: static figures, named after the notebook that draws them.

## Setup

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

With `football-transfer-fee-bayesian` next to this folder, notebook 00 seeds `data/raw` from its cache. The added leagues take hours at one request per second and can run from the terminal; the collection resumes where it stopped and never requests a cached response again:

```bash
.venv/bin/python src/run_collection.py
```

Then run the notebooks in order.

## Outputs

| file | content |
| --- | --- |
| `data/raw/player_matches.parquet` | one row per player and match of the career |
| `data/raw/transfers.parquet` | one row per transfer, with date, type, fee, clubs and competitions |
| `data/processed/age_reference.parquet` | expected share of minutes and goal difference per 90 per league and decimal age |
| `data/processed/match_states.parquet` | state of every player after each league decision |
| `data/processed/player_states.parquet` | monthly sections: active players with the two metrics and their percentiles |
| `data/processed/league_strength.parquet` | Bradley–Terry strength of each league every June and December |
| `data/processed/network_signings.csv` | network signings with date, type, fee, age, previous club, origin league and evaluation status |
| `data/processed/jamestown_index.parquet` | cross-fitted index of every player-month |
| `data/processed/jamestown_evaluation.csv` | shares at the top with bootstrap intervals, for the comparison and the tests |
| `data/processed/jamestown_latest.csv` | index of every ranked player on 1 December 2026 |
| `data/processed/match_index_signings.parquet` | index after every league decision of the signed players |
| `data/processed/jamestown_timing.csv` | moment of every evaluable signing: index at the transfer and a year before, lead time, age and experience |
| `viz/` | expected minutes by decimal age; network signings by status; Brighton and Union signings on the two metrics; all network signings on the two metrics; under-23 network signings on the two metrics; tests; capture curve; top 10 under-23 players of the index in eight leagues, in two figures; index match by match before four transfers |
