"""Resumable collection of the study's data. Run from the project root:

    .venv/bin/python notebooks/run_collection.py

1. Every league of the catalog: teams, rosters and the career match log of every roster player. Leagues and players already in the
   cache cost nothing, so in practice only the added leagues are requested, one at a time in the catalog order.
2. The transfer page of the leagues whose arrivals the study follows (`collect.TRANSFER_LEAGUES`) for the seasons 2018 to 2026.
3. The transfer history of every player who arrived in one of those leagues, except returns from loan, and is not yet in the cache:
   a player who never arrived there does not need one.
4. The names and tiers of the competitions seen in the tables.

Each step resumes where it stopped; `python notebooks/run_collection.py` can be run again at any time.
"""
from __future__ import annotations

from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import collect as c  # noqa: E402

TRANSFER_SEASONS = range(2018, 2027)


def collect_league(collector: c.Collector, league: str, clock: float) -> None:
    teams = collector.teams([league])
    before = len(collector.load("rosters.parquet", columns=["player_id"]))
    rosters = collector.rosters(teams, [league])
    if len(rosters) != before or not (collector.raw / "players.parquet").exists():
        collector.players(rosters)
    ids = rosters.loc[rosters["league"].eq(league), "player_id"].astype(str).drop_duplicates().tolist()
    print(f"== {league}: {len(ids):,} roster players | {(time.time() - clock) / 3600:.2f} h", flush=True)
    collector.player_histories(ids, kinds=("matches",))


def main() -> None:
    c.check_parsers()
    collector = c.Collector()
    clock = time.time()
    for league in c.LEAGUES:
        collect_league(collector, league, clock)
    listed = collector.league_transfers(c.TRANSFER_LEAGUES, TRANSFER_SEASONS)
    arrivals = listed[listed["direction"].eq("In") & ~listed["fee_text"].str.lower().str.contains("end of loan", na=False)]
    movers = arrivals["player_id"].astype(str).drop_duplicates().tolist()
    print(f"== league transfer pages: {len(listed):,} listed transfers, {len(arrivals):,} arrivals of {len(movers):,} players | "
          f"{(time.time() - clock) / 3600:.2f} h", flush=True)
    collector.player_histories(movers, kinds=("transfers",))
    collector.competitions()
    print(f"== done in {(time.time() - clock) / 3600:.2f} h", flush=True)


if __name__ == "__main__":
    main()
