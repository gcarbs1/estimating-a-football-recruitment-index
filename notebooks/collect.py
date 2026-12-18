"""Transfermarkt collection: league rosters, the career match log of every listed player, the transfer pages of every league and the
transfer history of the players who moved.

Only what the study needs is requested: no profiles and no market values. Every response goes through a disk cache (`data/raw/cache`, one
gzip file per URL) and the tables are written in checkpoints, so a run can stop at any moment and resume later, and a response already in
the cache is never requested again. The cache key and URLs are the same as in `football-transfer-fee-bayesian`, whose cache seeds this
project.

| step | request | table in `data/raw/` |
|---|---|---|
| teams | league page of each season | `teams.parquet`, `skipped_seasons.parquet` |
| rosters | detailed squad page of each team and season | `rosters.parquet`, `players.parquet` |
| match logs | match API (whole career) of every roster player | `player_matches.parquet`, `player_status.parquet` |
| league transfers | transfer page of each league and season | `league_transfer_ids.parquet` |
| transfer histories | transfer API of every player listed on those pages | `transfers.parquet`, `player_status.parquet` |
| competitions | competition API, for name and tier | `competitions.parquet` |
"""
from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor
from datetime import date, datetime, timezone
import gzip
import hashlib
import json
from pathlib import Path
import re
import time
from typing import Any
from urllib.parse import urlparse

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
import requests
from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw"
BASE_URL = "https://www.transfermarkt.com"
API_URL = "https://tmapi.transfermarkt.technology"
REQUEST_DELAY = 1.0
REQUEST_TIMEOUT = 30
CHECKPOINT_EVERY = 250
MAX_CONSECUTIVE_FAILURES = 10
COMPETITIONS_PER_REQUEST = 50
USER_AGENT = "football-data-research/0.1 (academic research)"

CORE = range(2014, 2027)
ADDED = range(2017, 2027)

# Analytical code -> (name, sources). A source is (Transfermarkt id, URL slug, season ids). In calendar-year leagues the Transfermarkt
# `saison_id` is the year before the season, so the last id of those leagues is skipped as a future season.
LEAGUES: dict[str, tuple[str, list[tuple[str, str, range]]]] = {
    "ENG-1": ("Premier League", [("GB1", "premier-league", CORE)]),
    "ESP-1": ("LaLiga", [("ES1", "laliga", CORE)]),
    "GER-1": ("Bundesliga", [("L1", "bundesliga", CORE)]),
    "ITA-1": ("Serie A", [("IT1", "serie-a", CORE)]),
    "FRA-1": ("Ligue 1", [("FR1", "ligue-1", CORE)]),
    "POR-1": ("Liga Portugal", [("PO1", "liga-portugal", CORE)]),
    "NED-1": ("Eredivisie", [("NL1", "eredivisie", CORE)]),
    "BRA-1": ("Brasileirão", [("BRA1", "campeonato-brasileiro-serie-a", CORE)]),
    "TUR-1": ("Süper Lig", [("TR1", "super-lig", CORE)]),
    "KSA-1": ("Saudi Pro League", [("SA1", "saudi-pro-league", CORE)]),
    "BEL-1": ("Jupiler Pro League", [("BE1", "jupiler-pro-league", CORE)]),
    "DEN-1": ("Superliga", [("DK1", "superligaen", CORE)]),
    "SUI-1": ("Super League", [("C1", "super-league", CORE)]),
    "AUT-1": ("Austrian Bundesliga", [("A1", "bundesliga", CORE)]),
    "USA-1": ("MLS", [("MLS1", "major-league-soccer", CORE)]),
    "MEX-1": ("Liga MX", [("MEXA", "liga-mx-apertura", CORE)]),
    "ENG-2": ("Championship", [("GB2", "championship", CORE)]),
    "ESP-2": ("LaLiga 2", [("ES2", "laliga2", CORE)]),
    "GER-2": ("2. Bundesliga", [("L2", "2-bundesliga", CORE)]),
    "ITA-2": ("Serie B", [("IT2", "serie-b", CORE)]),
    "FRA-2": ("Ligue 2", [("FR2", "ligue-2", CORE)]),
    "ARG-1": ("Liga Profesional", [("AR1N", "torneo-apertura", range(2014, 2024)),
                                   ("ARG1", "liga-profesional-de-futbol", range(2024, 2027))]),
    "RUS-1": ("Premier Liga", [("RU1", "premier-liga", CORE)]),
    "GRE-1": ("Super League 1", [("GR1", "super-league-1", CORE)]),
    "SCO-1": ("Scottish Premiership", [("SC1", "scottish-premiership", CORE)]),
    "CZE-1": ("Chance Liga", [("TS1", "chance-liga", CORE)]),
    "CRO-1": ("SuperSport HNL", [("KR1", "supersport-hnl", CORE)]),
    "UKR-1": ("Ukrainian Premier League", [("UKR1", "premier-liga", CORE)]),
    "SRB-1": ("Super liga Srbije", [("SER1", "super-liga-srbije", CORE)]),
    "JPN-1": ("J1 League", [("JAP1", "j1-league", CORE)]),
    # Added in this project, in collection priority order.
    "BEL-2": ("Challenger Pro League", [("BE2", "challenger-pro-league", ADDED)]),
    "SWE-1": ("Allsvenskan", [("SE1", "allsvenskan", ADDED)]),
    "NOR-1": ("Eliteserien", [("NO1", "eliteserien", ADDED)]),
    "NED-2": ("Eerste Divisie", [("NL2", "keuken-kampioen-divisie", ADDED)]),
    "ENG-3": ("League One", [("GB3", "league-one", ADDED)]),
    "GER-3": ("3. Liga", [("L3", "3-liga", ADDED)]),
    "POL-1": ("Ekstraklasa", [("PL1", "pko-bp-ekstraklasa", ADDED)]),
    "COL-1": ("Primera A", [("COLP", "liga-dimayor-apertura", ADDED)]),
    "PAR-1": ("Primera División Paraguay", [("PR1A", "primera-division-apertura", ADDED)]),
    "URU-1": ("Primera División Uruguay", [("URU1", "primera-division-apertura", ADDED)]),
    "ECU-1": ("LigaPro Serie A", [("EL1A", "ligapro-serie-a-primera-etapa", range(2017, 2024)),
                                  ("EC1N", "ligapro-serie-a", range(2024, 2027))]),
    "SCO-2": ("Scottish Championship", [("SC2", "scottish-championship", ADDED)]),
    "POR-2": ("Liga Portugal 2", [("PO2", "liga-portugal-2", ADDED)]),
    "DEN-2": ("1. Division", [("DK2", "1-division", ADDED)]),
    "AUS-1": ("A-League Men", [("AUS1", "a-league-men", ADDED)]),
    "ENG-4": ("League Two", [("GB4", "league-two", ADDED)]),
    "IRL-1": ("League of Ireland Premier Division", [("IR1", "league-of-ireland-premier-division", ADDED)]),
    "NOR-2": ("OBOS-ligaen", [("NO2", "obos-ligaen", ADDED)]),
}
CORE_LEAGUES = list(LEAGUES)[:30]
ADDED_LEAGUES = list(LEAGUES)[30:]
# Leagues whose arrivals are followed: the core leagues, where every arriving player is on a roster whose transfer histories are cached,
# and the added leagues where a club of the Jamestown network played (Union, IK Start, Grimsby, Melbourne Victory, Shelbourne).
TRANSFER_LEAGUES = CORE_LEAGUES + ["BEL-2", "NOR-1", "NOR-2", "ENG-4", "AUS-1", "IRL-1"]
SOURCE_TO_CODE = {source: code for code, (_, sources) in LEAGUES.items() for source, _, _ in sources}
# Other official stages of the same league, seen in the match logs but not used to list the clubs.
STAGE_ALIASES = {"MEX1": "MEX-1", "ARGC": "ARG-1", "COL1": "COL-1", "COLF": "COL-1", "PR1C": "PAR-1", "URUC": "URU-1",
                 "URUI": "URU-1", "EL1S": "ECU-1", "LPPL": "ECU-1",
                 "JL11": "JPN-1", "JL12": "JPN-1", "J1YV": "JPN-1"}
LEAGUE_OF_SOURCE = {**SOURCE_TO_CODE, **STAGE_ALIASES}

TEAM_RE = re.compile(r"^/(?P<slug>[^/]+)/kader/verein/(?P<team_id>\d+)/saison_id/(?P<season_id>\d+)")
PLAYER_RE = re.compile(r"^/(?P<slug>[^/]+)/profil/spieler/(?P<player_id>\d+)")
TRANSFER_LINK_RE = re.compile(r"/spieler/(?P<player_id>\d+)/transfer_id/(?P<transfer_id>\d+)")
BIRTH_DMY_RE = re.compile(r"(?P<day>\d{1,2})/(?P<month>\d{1,2})/(?P<year>\d{4})\s*\(")
BIRTH_MDY_RE = re.compile(r"(?P<month>[A-Z][a-z]{2}) (?P<day>\d{1,2}), (?P<year>\d{4})\s*\(")
TRANSFER_COLUMNS = ["transfer_id", "player_id", "transfer_date", "season_id", "transfer_type", "is_pending", "fee_eur", "fee_currency",
                    "from_club_id", "from_competition_id", "from_country_id", "to_club_id", "to_competition_id", "to_country_id",
                    "contract_until", "remaining_contract_days", "age"]

# One row per player and match.
MATCH_SCHEMA = pa.schema([
    ("player_id", pa.string()), ("game_id", pa.string()), ("source_competition_id", pa.string()), ("competition_type_id", pa.int64()),
    ("is_national_game", pa.bool_()), ("season_id", pa.int64()), ("round_id", pa.int64()), ("match_date_utc", pa.string()),
    ("match_duration", pa.int64()), ("club_id", pa.string()), ("opponent_club_id", pa.string()), ("venue", pa.string()),
    ("participation_state", pa.string()), ("position_id", pa.float64()), ("is_starter", pa.bool_()), ("is_captain", pa.bool_()),
    ("minutes_played", pa.int64()), ("substituted_in", pa.float64()), ("substituted_out", pa.float64()), ("club_points", pa.int64()),
    ("team_goals_on_pitch", pa.float64()), ("opponent_goals_on_pitch", pa.float64()), ("goals", pa.float64()), ("assists", pa.float64()),
    ("own_goals", pa.float64()), ("penalty_goals", pa.float64()),
])


# Parsers: responses to tables, without network access --------------------------------------------------------------------

def _obj(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _number(value: Any) -> float | None:
    if isinstance(value, dict):
        value = value.get("minute")
    return None if value is None or isinstance(value, bool) else float(value)


def parse_birth_date(text: str) -> str | None:
    """Birth date from a roster cell such as `19/09/1999 (20)` or `Sep 19, 1999 (20)`."""

    text = " ".join(text.split())
    try:
        match = BIRTH_DMY_RE.search(text)
        if match:
            return date(int(match["year"]), int(match["month"]), int(match["day"])).isoformat()
        match = BIRTH_MDY_RE.search(text)
        if match:
            return datetime.strptime(f"{match['month']} {match['day']} {match['year']}", "%b %d %Y").date().isoformat()
    except ValueError:
        return None
    return None


def parse_teams(html: str, code: str, source: str, season_id: int) -> pd.DataFrame:
    rows = []
    for anchor in BeautifulSoup(html, "html.parser").select('a[href*="/kader/verein/"]'):
        match = TEAM_RE.match(urlparse(str(anchor.get("href", ""))).path)
        if match and int(match["season_id"]) == season_id:
            rows.append({"league": code, "source_competition_id": source, "season_id": season_id, "team_id": match["team_id"],
                         "team_name": " ".join((anchor.get("title") or anchor.get_text(" ", strip=True)).split()),
                         "roster_url": f"{BASE_URL}/{match['slug']}/kader/verein/{match['team_id']}/saison_id/{season_id}/plus/1"})
    columns = ["league", "source_competition_id", "season_id", "team_id", "team_name", "roster_url"]
    return pd.DataFrame(rows, columns=columns).drop_duplicates(["season_id", "team_id"])


def parse_roster(html: str, code: str, season_id: int, team_id: str) -> pd.DataFrame:
    rows = []
    for tr in BeautifulSoup(html, "html.parser").select("tr.odd, tr.even"):
        anchor = tr.select_one('td.posrela td.hauptlink a[href*="/profil/spieler/"]')
        match = PLAYER_RE.match(urlparse(str(anchor.get("href", ""))).path) if anchor else None
        if not match:
            continue
        position = tr.select_one("td.rueckennummer[title]")
        birth = None
        for cell in tr.find_all("td", class_="zentriert", recursive=False):
            birth = parse_birth_date(cell.get_text(" ", strip=True))
            if birth:
                break
        rows.append({"league": code, "season_id": season_id, "team_id": str(team_id), "player_id": match["player_id"],
                     "player_name": " ".join(anchor.get_text(" ", strip=True).split()),
                     "position": position.get("title", "") if position else "", "birth_date": birth})
    return pd.DataFrame(rows, columns=["league", "season_id", "team_id", "player_id", "player_name", "position", "birth_date"]).drop_duplicates(
        ["season_id", "team_id", "player_id"])


def match_rows(payload: dict[str, Any], player_id: str) -> list[dict[str, Any]]:
    rows = []
    for event in _obj(payload.get("data", payload)).get("performance", []) or []:
        game, clubs, stats = _obj(event.get("gameInformation")), _obj(event.get("clubsInformation")), _obj(event.get("statistics"))
        club, opponent = _obj(clubs.get("club")), _obj(clubs.get("opponent"))
        general, playing = _obj(stats.get("generalStatistics")), _obj(stats.get("playingTimeStatistics"))
        goals = _obj(stats.get("goalStatistics"))
        minutes = playing.get("playedMinutes")
        row = {
            "player_id": str(player_id), "game_id": str(game.get("gameId")), "source_competition_id": str(game.get("competitionId")),
            "competition_type_id": game.get("competitionTypeId"), "is_national_game": game.get("isNationalGame"),
            "season_id": game.get("seasonId"), "round_id": game.get("gameDay"), "match_date_utc": _obj(game.get("date")).get("dateTimeUTC"),
            "match_duration": game.get("gameDuration"),
            "club_id": None if club.get("clubId") is None else str(club.get("clubId")),
            "opponent_club_id": None if opponent.get("clubId") is None else str(opponent.get("clubId")),
            "venue": club.get("venue"), "participation_state": general.get("participationState"),
            "position_id": _number(general.get("positionId")), "is_starter": playing.get("isStarting"), "is_captain": general.get("isCaptain"),
            "minutes_played": 0 if minutes is None else int(minutes), "substituted_in": _number(playing.get("substitutedIn")),
            "substituted_out": _number(playing.get("substitutedOut")), "club_points": club.get("points"),
            "team_goals_on_pitch": _number(goals.get("teamGoalsOnThePitch")),
            "opponent_goals_on_pitch": _number(goals.get("opponentGoalsOnThePitch")),
            "goals": _number(goals.get("goalsScoredTotal")), "assists": _number(goals.get("assists")),
            "own_goals": _number(goals.get("ownGoalsScored")), "penalty_goals": _number(goals.get("penaltyShooterGoalsScored")),
        }
        rows.append(row)
    return rows


def parse_matches(payload: dict[str, Any], player_id: str) -> pd.DataFrame:
    return pa.Table.from_pylist(match_rows(payload, player_id), schema=MATCH_SCHEMA).to_pandas()


def parse_transfers(payload: dict[str, Any], player_id: str) -> pd.DataFrame:
    history, rows = _obj(_obj(payload.get("data")).get("history")), []
    for pending, entries in [(False, history.get("terminated")), (True, history.get("pending"))]:
        for entry in entries or []:
            source, destination, details = _obj(entry.get("transferSource")), _obj(entry.get("transferDestination")), _obj(entry.get("details"))
            fee = _obj(details.get("fee"))
            rows.append({
                "transfer_id": str(entry.get("id")), "player_id": str(player_id), "transfer_date": details.get("date"),
                "season_id": details.get("seasonId"), "transfer_type": _obj(entry.get("typeDetails")).get("type"), "is_pending": pending,
                "fee_eur": fee.get("value") if fee.get("currency") in ("EUR", "") else None, "fee_currency": fee.get("currency") or None,
                "from_club_id": source.get("clubId") or None, "from_competition_id": source.get("competitionId") or None,
                "from_country_id": source.get("countryId"), "to_club_id": destination.get("clubId") or None,
                "to_competition_id": destination.get("competitionId") or None, "to_country_id": destination.get("countryId"),
                "contract_until": details.get("contractUntilDate"), "remaining_contract_days": _obj(details.get("remainingContractPeriod")).get("days"),
                "age": details.get("age"),
            })
    return pd.DataFrame(rows, columns=TRANSFER_COLUMNS)


def parse_competitions(payload: dict[str, Any]) -> pd.DataFrame:
    rows = [{"competition_id": str(item.get("id")), "competition_name": item.get("name"), "competition_type_id": item.get("typeId"),
             "country_id": _obj(item.get("originDetails")).get("countryId"), "is_tournament": _obj(item.get("baseDetails")).get("isTournament")}
            for item in payload.get("data") or [] if isinstance(item, dict) and item.get("id")]
    return pd.DataFrame(rows, columns=["competition_id", "competition_name", "competition_type_id", "country_id", "is_tournament"])


def parse_league_transfers(html: str, source: str, season_id: int) -> pd.DataFrame:
    """Transfers listed on a league transfer page: transfer and player ids, direction (`In` or `Out` for the listed club) and fee text.
    A page that serves another season returns no rows."""

    columns = ["source_competition_id", "season_id", "transfer_id", "player_id", "direction", "fee_text"]
    soup = BeautifulSoup(html, "html.parser")
    description = soup.find("meta", attrs={"name": "description"})
    served = re.search(r"\bin the season (\d{4})\b", description.get("content", "") if description else "", flags=re.IGNORECASE)
    if served and int(served.group(1)) != season_id:
        return pd.DataFrame(columns=columns)
    rows = []
    for table in soup.select("table"):
        head = table.select_one("thead th")
        direction = head.get_text(strip=True) if head else ""
        for tr in table.select("tbody tr"):
            link = tr.select_one('a[href*="/transfer_id/"]')
            match = TRANSFER_LINK_RE.search(str(link.get("href", ""))) if link else None
            if match:
                cells = tr.find_all("td", recursive=False)
                rows.append({"source_competition_id": source, "season_id": season_id, "transfer_id": match["transfer_id"],
                             "player_id": match["player_id"], "direction": direction,
                             "fee_text": cells[-1].get_text(" ", strip=True) if cells else ""})
    return pd.DataFrame(rows, columns=columns).drop_duplicates(["transfer_id", "direction"])


def check_parsers() -> None:
    """Synthetic responses with the structure of the real pages check the parsers before any request."""

    squad = """<table class="items"><tbody><tr class="odd">
      <td class="zentriert rueckennummer" title="Goalkeeper"><div class="rn_nummer">31</div></td>
      <td class="posrela"><table class="inline-table"><tr><td class="hauptlink"><a href="/diogo-costa/profil/spieler/357153">Diogo Costa</a></td></tr></table></td>
      <td class="zentriert">19/09/1999 (20)</td><td class="zentriert">01/07/2019</td></tr></tbody></table>"""
    roster = parse_roster(squad, "POR-1", 2019, "720")
    assert parse_teams('<a href="/fc-porto/kader/verein/720/saison_id/2019">FC Porto</a>', "POR-1", "PO1", 2019)["team_id"].tolist() == ["720"]
    assert roster["player_id"].tolist() == ["357153"] and roster["birth_date"].tolist() == ["1999-09-19"]
    assert parse_birth_date("01/07/2019") is None and parse_birth_date("Sep 19, 1999 (20)") == "1999-09-19"
    games = parse_matches({"data": {"performance": [{"gameInformation": {"gameId": "2", "competitionId": "PO1", "seasonId": 2019},
                                                      "clubsInformation": {"club": {"clubId": "720", "points": 3}},
                                                      "statistics": {"generalStatistics": {"participationState": "played"},
                                                                     "playingTimeStatistics": {"playedMinutes": 30, "isStarting": False},
                                                                     "goalStatistics": {"goalsScoredTotal": 1, "teamGoalsOnThePitch": 2}}}]}},
                          "357153")
    assert games.loc[0, ["club_points", "minutes_played", "goals", "team_goals_on_pitch"]].tolist() == [3, 30, 1, 2]
    assert pd.isna(games.loc[0, "opponent_goals_on_pitch"])
    transfers = parse_transfers({"data": {"history": {"terminated": [
        {"id": "1", "transferSource": {"competitionId": "BRA1", "clubId": "1023"}, "transferDestination": {"competitionId": "ES1", "clubId": "418"},
         "details": {"date": "2024-07-21", "seasonId": 2024, "contractUntilDate": "2030-06-30", "fee": {"value": 47500000, "currency": "EUR"},
                     "remainingContractPeriod": {"days": 344}}, "typeDetails": {"type": "STANDARD"}}], "pending": []}}}, "971570")
    assert transfers.loc[0, ["fee_eur", "remaining_contract_days", "to_competition_id"]].tolist() == [47500000, 344, "ES1"]
    page = """<table><thead><tr><th>In</th><th>Fee</th></tr></thead><tbody><tr><td>Player</td>
      <td><a href="/jumplist/transfers/spieler/12/transfer_id/345">x</a></td><td>End of loan</td></tr></tbody></table>"""
    listed = parse_league_transfers(page, "GB1", 2024)
    assert listed[["transfer_id", "player_id", "direction", "fee_text"]].values.tolist() == [["345", "12", "In", "End of loan"]]
    assert parse_competitions({"success": False}).empty


# Collector ------------------------------------------------------------------------------------------------------------

def cache_path(cache: Path, url: str, kind: str) -> Path:
    parsed = urlparse(url)
    label = re.sub(r"[^a-zA-Z0-9]+", "-", parsed.netloc.split(".")[0] + parsed.path)
    return cache / f"{label.strip('-')[-80:]}-{hashlib.sha256(url.encode()).hexdigest()[:16]}.{'json' if kind == 'json' else 'html'}.gz"


def performance_url(player_id: str) -> str:
    return f"{API_URL}/player/{player_id}/performance-game"


def transfer_history_url(player_id: str) -> str:
    return f"{API_URL}/transfer/history/player/{player_id}"


def _cached_match_table(args: tuple[str, list[str]]) -> pa.Table:
    cache, player_ids = Path(args[0]), args[1]
    rows: list[dict[str, Any]] = []
    for player_id in player_ids:
        path = cache_path(cache, performance_url(player_id), "json")
        if path.exists():
            rows.extend(match_rows(json.loads(gzip.decompress(path.read_bytes())), player_id))
    return pa.Table.from_pylist(rows, schema=MATCH_SCHEMA)


class Collector:
    """Cached requests and Parquet tables written in checkpoints."""

    def __init__(self, raw: Path = RAW, delay: float = REQUEST_DELAY) -> None:
        self.raw, self.cache, self.delay = raw, raw / "cache", delay
        self.cache.mkdir(parents=True, exist_ok=True)
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": USER_AGENT, "Accept": "application/json, text/html;q=0.9, */*;q=0.8"})
        self.requests = self.hits = 0

    def cache_path(self, url: str, kind: str) -> Path:
        return cache_path(self.cache, url, kind)

    def fetch(self, url: str, kind: str = "text") -> Any:
        """Read from the cache or download, with a pause between requests and three attempts. A 404 from the API is cached too."""

        path = self.cache_path(url, kind)
        if path.exists():
            self.hits += 1
            text = gzip.decompress(path.read_bytes()).decode("utf-8")
            return json.loads(text) if kind == "json" else text
        error: Exception | None = None
        for attempt in range(3):
            try:
                time.sleep(self.delay)
                self.requests += 1
                response = self.session.get(url, timeout=REQUEST_TIMEOUT)
                if response.status_code == 404 and kind == "json":
                    value: Any = {"success": False, "message": "Not found"}
                else:
                    response.raise_for_status()
                    value = response.json() if kind == "json" else response.text
                serialized = json.dumps(value, ensure_ascii=False) if kind == "json" else value
                temporary = path.with_suffix(path.suffix + ".tmp")
                temporary.write_bytes(gzip.compress(serialized.encode("utf-8")))
                temporary.replace(path)
                return value
            except Exception as exc:
                error = exc
                time.sleep(2 ** attempt)
        response = getattr(error, "response", None)
        cause = f"HTTP {response.status_code}" if response is not None else f"{type(error).__name__}: {error}"
        raise RuntimeError(f"Failed to collect {url} ({cause})") from error

    def load(self, name: str, **kwargs: Any) -> pd.DataFrame:
        path = self.raw / name
        return pd.read_parquet(path, **kwargs) if path.exists() else pd.DataFrame()

    def save(self, frame: pd.DataFrame, name: str) -> None:
        temporary = self.raw / (name + ".tmp")
        frame.to_parquet(temporary, index=False)
        temporary.replace(self.raw / name)

    # Steps -------------------------------------------------------------------------------------------------------------

    def teams(self, leagues: list[str]) -> pd.DataFrame:
        """Clubs of each league and season. A season the source does not have (the page shows another season) is recorded and skipped."""

        teams, skipped = self.load("teams.parquet"), self.load("skipped_seasons.parquet")
        done = set(zip(teams.get("source_competition_id", []), teams.get("season_id", []))) | \
            set(zip(skipped.get("source_competition_id", []), skipped.get("season_id", [])))
        new_skips = []
        try:
            for code in leagues:
                for source, slug, seasons in LEAGUES[code][1]:
                    for season in seasons:
                        if (source, season) in done:
                            continue
                        url = f"{BASE_URL}/{slug}/startseite/wettbewerb/{source}/plus/?saison_id={season}"
                        try:
                            parsed = parse_teams(self.fetch(url), code, source, season)
                        except Exception as exc:
                            print(f"Teams skipped {code} {season}: {exc}")
                            continue
                        if parsed.empty:
                            new_skips.append({"league": code, "source_competition_id": source, "season_id": season})
                            print(f"Season not served by the source: {code} ({source}) {season}")
                        else:
                            teams = pd.concat([teams, parsed], ignore_index=True)
                        done.add((source, season))
        finally:
            if not teams.empty:
                self.save(teams, "teams.parquet")
            if new_skips:
                self.save(pd.concat([skipped, pd.DataFrame(new_skips)], ignore_index=True), "skipped_seasons.parquet")
        return teams

    def rosters(self, teams: pd.DataFrame, leagues: list[str]) -> pd.DataFrame:
        rosters = self.load("rosters.parquet")
        done = set(zip(rosters.get("league", []), rosters.get("season_id", []), rosters.get("team_id", [])))
        target = teams[teams["league"].isin(leagues)]
        pending = [t for t in target.itertuples(index=False) if (t.league, int(t.season_id), str(t.team_id)) not in done]
        print(f"Pending rosters: {len(pending):,} of {len(target):,}", flush=True)
        new, clock, failures = [], time.time(), 0
        try:
            for number, team in enumerate(pending, 1):
                try:
                    new.append(parse_roster(self.fetch(team.roster_url), team.league, int(team.season_id), str(team.team_id)))
                    failures = 0
                except Exception as exc:
                    failures += 1
                    print(f"Roster skipped {team.league} {team.season_id} {team.team_id}: {exc}")
                    if failures >= MAX_CONSECUTIVE_FAILURES:
                        print(f"{failures} consecutive failures: the site stopped answering. {len(pending) - number:,} rosters left for the next run.",
                              flush=True)
                        break
                if number % CHECKPOINT_EVERY == 0:
                    rosters, new = pd.concat([rosters, *new], ignore_index=True), []
                    self.save(rosters, "rosters.parquet")
                    print(f"{number:,}/{len(pending):,} rosters | {self.requests:,} requests | {(time.time() - clock) / 60:.1f} min", flush=True)
        finally:
            if new:
                rosters = pd.concat([rosters, *new], ignore_index=True)
            if not rosters.empty:
                self.save(rosters, "rosters.parquet")
        return rosters

    def players(self, rosters: pd.DataFrame) -> pd.DataFrame:
        """One row per roster player, with the latest position and the most frequent birth date on the roster pages."""

        ordered = rosters.sort_values("season_id")
        latest = ordered.drop_duplicates("player_id", keep="last").set_index("player_id")
        birth = ordered.dropna(subset=["birth_date"]).groupby("player_id")["birth_date"].agg(lambda d: d.mode().iloc[0])
        players = pd.DataFrame({"player_id": latest.index, "player_name": latest["player_name"].to_numpy(), "position": latest["position"].to_numpy()})
        players["birth_date"] = pd.to_datetime(players["player_id"].map(birth), errors="coerce")
        self.save(players, "players.parquet")
        return players

    def player_histories(self, player_ids: list[str], kinds: tuple[str, ...] = ("matches", "transfers"),
                         max_players: int | None = None) -> None:
        """Career matches and/or transfer histories. Responses go to the cache only; `rebuild_tables` turns them into tables.

        `player_status.parquet` records, per player, whether each response is in the cache.
        """

        status = self.load("player_status.parquet")
        if status.empty:
            status = pd.DataFrame(columns=["player_id", "matches_ok", "transfers_ok", "collected_at", "error"])
        known = status.set_index("player_id")
        flags = {k: known[f"{k}_ok"].fillna(False).astype(bool) if f"{k}_ok" in known else pd.Series(dtype=bool) for k in kinds}
        pending = [p for p in player_ids if not all(bool(flags[k].get(p, False)) for k in kinds)]
        pending = pending if max_players is None else pending[:max_players]
        print(f"Players: {len(player_ids):,} | complete: {len(player_ids) - len(pending):,} | this run: {len(pending):,}", flush=True)
        updates, start_requests, clock, failures = [], self.requests, time.time(), 0

        def checkpoint() -> None:
            nonlocal status, updates
            if updates:
                new = pd.DataFrame(updates)
                merged = status.set_index("player_id").combine_first(new.set_index("player_id"))
                merged.update(new.set_index("player_id"))
                status = merged.reset_index()
                self.save(status, "player_status.parquet")
                updates = []

        try:
            for number, player_id in enumerate(pending, 1):
                row = {"player_id": player_id, "collected_at": _now(), "error": None}
                try:
                    if "matches" in kinds:
                        self.fetch(performance_url(player_id), "json")
                        row["matches_ok"] = True
                    if "transfers" in kinds:
                        self.fetch(transfer_history_url(player_id), "json")
                        row["transfers_ok"] = True
                    failures = 0
                except Exception as exc:
                    row["error"] = f"{type(exc).__name__}: {exc}"
                    failures += 1
                    if failures >= MAX_CONSECUTIVE_FAILURES:
                        print(f"{failures} consecutive failures (last: {exc}): the API stopped answering. {len(pending) - number:,} players left.",
                              flush=True)
                        updates.append(row)
                        break
                updates.append(row)
                if number % CHECKPOINT_EVERY == 0:
                    checkpoint()
                    rate = (time.time() - clock) / number
                    print(f"{number:,}/{len(pending):,} players | {self.requests - start_requests:,} requests | {(time.time() - clock) / 60:.0f} min | "
                          f"~{rate * (len(pending) - number) / 3600:.1f} h left", flush=True)
        finally:
            checkpoint()

    def rebuild_tables(self, workers: int = 10, chunk: int = 1500) -> dict[str, int]:
        """Parse every cached player response into `player_matches.parquet` and `transfers.parquet`."""

        status = self.load("player_status.parquet")
        ids = sorted(status.loc[status["matches_ok"].fillna(False).astype(bool), "player_id"].astype(str), key=int)
        chunks = [(str(self.cache), ids[i:i + chunk]) for i in range(0, len(ids), chunk)]
        temporary = self.raw / "player_matches.parquet.tmp"
        rows = 0
        with pq.ParquetWriter(temporary, MATCH_SCHEMA, compression="zstd") as writer, ProcessPoolExecutor(workers) as pool:
            for table in pool.map(_cached_match_table, chunks):
                writer.write_table(table)
                rows += table.num_rows
        temporary.replace(self.raw / "player_matches.parquet")

        transfer_ids = status.loc[status["transfers_ok"].fillna(False).astype(bool), "player_id"].astype(str)
        frames = []
        for player_id in transfer_ids:
            path = self.cache_path(transfer_history_url(player_id), "json")
            if path.exists():
                frames.append(parse_transfers(json.loads(gzip.decompress(path.read_bytes())), player_id))
        transfers = pd.concat([f for f in frames if not f.empty], ignore_index=True)
        self.save(transfers, "transfers.parquet")
        return {"player_matches": rows, "transfers": len(transfers)}

    def league_transfers(self, leagues: list[str], seasons: range) -> pd.DataFrame:
        """Transfer and player ids listed on the transfer page of each league and season (summer and winter windows together), for the
        seasons of `seasons` that the league's source covers."""

        found = self.load("league_transfer_ids.parquet")
        done = set(zip(found.get("source_competition_id", []), found.get("season_id", [])))
        new = []
        sources = [(source, slug, [y for y in valid if y in seasons]) for code in leagues for source, slug, valid in LEAGUES[code][1]]
        for source, slug, source_seasons in sources:
            for season in source_seasons:
                if (source, season) in done:
                    continue
                try:
                    new.append(parse_league_transfers(self.fetch(f"{BASE_URL}/{slug}/transfers/wettbewerb/{source}/saison_id/{season}"),
                                                      source, season))
                except Exception as exc:
                    print(f"League transfers skipped {source} {season}: {exc}")
        if new:
            found = pd.concat([found, *new], ignore_index=True).drop_duplicates(["source_competition_id", "season_id", "transfer_id"])
            self.save(found, "league_transfer_ids.parquet")
        return found

    def competitions(self) -> pd.DataFrame:
        competitions = self.load("competitions.parquet")
        known = set(competitions.get("competition_id", []))
        seen = set(self.load("player_matches.parquet", columns=["source_competition_id"])["source_competition_id"].dropna())
        transfers = self.load("transfers.parquet")
        for column in ["from_competition_id", "to_competition_id"]:
            seen |= set(transfers.get(column, pd.Series(dtype=str)).dropna())
        missing = sorted(seen - known)
        new = []
        for start in range(0, len(missing), COMPETITIONS_PER_REQUEST):
            batch = missing[start:start + COMPETITIONS_PER_REQUEST]
            try:
                new.append(parse_competitions(self.fetch(f"{API_URL}/competitions?" + "&".join(f"ids[]={c}" for c in batch), "json")))
            except Exception as exc:
                print(f"Competitions {batch[0]}..{batch[-1]} failed: {exc}")
        if new:
            competitions = pd.concat([competitions, *new], ignore_index=True).drop_duplicates("competition_id", keep="last")
            self.save(competitions, "competitions.parquet")
        return competitions


# One-time import from sibling projects ----------------------------------------------------------------------------------

def seed_from_projects(raw: Path, bayesian_raw: Path, domino_histories: Path | None = None) -> dict[str, int]:
    """Copy the raw tables and the response cache of `football-transfer-fee-bayesian`, which used the same URLs and cache keys, and add
    the transfer histories cached by `transfer-market-domino-analysis`. On APFS the copy is a clone and takes no extra space. Nothing is
    overwritten: the import only runs into an empty `data/raw`."""

    import shutil
    import subprocess

    if (raw / "teams.parquet").exists():
        return {"imported": 0}
    raw.mkdir(parents=True, exist_ok=True)
    for name in ["teams", "skipped_seasons", "rosters", "players", "competitions"]:
        shutil.copy2(bayesian_raw / f"{name}.parquet", raw / f"{name}.parquet")
    target = raw / "cache"
    if subprocess.run(["cp", "-cR", str(bayesian_raw / "cache"), str(target)], capture_output=True).returncode != 0:
        shutil.copytree(bayesian_raw / "cache", target, dirs_exist_ok=True)
    old = pd.read_parquet(bayesian_raw / "player_status.parquet")
    pd.DataFrame({"player_id": old["player_id"].astype(str), "matches_ok": old["status"].eq("ok"), "transfers_ok": old["status"].eq("ok"),
                  "collected_at": old["collected_at"], "error": old["error"]}).to_parquet(raw / "player_status.parquet", index=False)
    seeded = 0
    if domino_histories is not None and domino_histories.exists():
        for path in domino_histories.rglob("*.json"):
            destination = cache_path(target, transfer_history_url(path.stem), "json")
            text = path.read_text()
            if not destination.exists() and '"success": true' in text[:200]:
                destination.write_bytes(gzip.compress(text.encode("utf-8")))
                seeded += 1
    return {"players": len(old), "cached_files": sum(1 for _ in target.iterdir()), "transfer_histories_added": seeded}
