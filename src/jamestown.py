"""Open Jamestown index: a match-by-match index of players, the signings of the Jamestown network and positive-unlabeled learning.

Ages are decimal (17.0, 17.1, ..., 18.0). Every league and decimal age has a reference built from all seasons: the share of minutes that
players of that age get when they are a selection decision, and their on-pitch goal difference per 90. After every league match where a
player was a selection decision, his state is updated recursively, older decisions keeping a fixed share of their weight: minutes for his
age is the ratio of the minutes he played to the minutes expected for his age, as in a relative-age index, and goal difference for his age
is his on-pitch goal difference per 90 above the one expected for his age. The state carries across clubs and leagues, needs no minimum
of minutes and no window of games, and is read on the first day of every month to rank the active players of each league and position.
The model combines the two metrics in standard deviations from the players of the same league, month and position, and its score
is read as a percentile and as a multiple of the median player of that league and position.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow.parquet as pq
from scipy import sparse
from scipy.signal import lfilter
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import roc_auc_score

from collect import LEAGUE_OF_SOURCE, LEAGUES

# Every outfield player belongs to one group, his main position on Transfermarkt. Goalkeepers are collected but used for nothing.
MAIN_POSITION_GROUP = {"Defender": "DF", "Midfield": "MF", "Attack": "FW"}
GROUPS = ["DF", "MF", "FW"]
GROUP_NAMES = {"DF": "Defenders", "MF": "Midfielders", "FW": "Attackers"}
GOALKEEPER_POSITION_ID = 1
AGE_STEP = 0.1  # decimal ages: 17.0, 17.1, ..., 17.9, 18.0
FIRST_AGE, LAST_AGE = 15.0, 42.0
AGE_SPAN = 0.5  # years pooled on each side of a decimal age in the league reference curves
REFERENCE_PRIOR = 500.0  # decisions of the all-league curve blended into each league's curve
MEMORY = 0.94  # share of the state kept after each new decision: half-life of about eleven decisions
PRIOR_MATCHES = 5.0  # full matches of prior in both metrics
ACTIVE_DAYS = 365
Z_CLIP = 4.0  # standard deviations: a few players with very few minutes would otherwise dominate a cell
RATIO_FEATURES = {"minutes_for_age"}  # ratios are compared on the log scale
FEATURES = ["minutes_for_age", "goal_difference_for_age"]
FEATURE_NAMES = {"minutes_for_age": "Minutes for his age", "goal_difference_for_age": "Goal difference for his age"}
FEATURE_COLUMNS = ["minutes_share", "minutes_for_age", "goal_difference_90", "goal_difference_for_age"]
CELL = ["month", "league", "group"]
SELECTION_STATES = {"played", "in squad", "not in squad"}
SIGNING_TYPES = {"STANDARD", "ACTIVE_LOAN_TRANSFER"}
MATCH_COLUMNS = ["player_id", "game_id", "source_competition_id", "is_national_game", "match_date_utc", "match_duration", "club_id",
                 "participation_state", "position_id", "minutes_played", "team_goals_on_pitch", "opponent_goals_on_pitch"]


@dataclass(frozen=True)
class NetworkClub:
    club_id: str
    name: str
    entry: str
    evidence: str


# Network clubs and the first day their signings count. Dates are the public announcement or the earliest public evidence found.
NETWORK = [
    NetworkClub("1237", "Brighton & Hove Albion", "2009-05-01", "Tony Bloom chairman since 2009; Jamestown's founding club"),
    NetworkClub("3948", "Union Saint-Gilloise", "2018-05-29", "Bloom's majority purchase, May 2018"),
    NetworkClub("1047", "Como 1907", "2019-07-01", "Named as a Jamestown client by Hearts (Nov 2024); assumed from the 2019 takeover"),
    NetworkClub("2502", "CD Castellón", "2026-02-01", "The Times, February 2026"),
    NetworkClub("43", "Heart of Midlothian", "2024-11-01", "Club announcement, November 2024"),
    NetworkClub("267", "IK Start", "2024-12-01", "Club announcement, December 2024"),
    NetworkClub("1034", "Grimsby Town", "2024-10-01", "Jason Stockwood, The Guardian, October 2024"),
    NetworkClub("2288", "Swansea City", "2026-06-01", "Club announcement, June 2026"),
    NetworkClub("4", "1. FC Nürnberg", "2025-06-01", "Club announcement, June 2025"),
    NetworkClub("7006", "Melbourne Victory", "2025-03-06", "Club announcement, 6 March 2025"),
    NetworkClub("3909", "Shelbourne", "2025-01-29", "Club announcement, 29 January 2025"),
]
ANALYSIS_START = pd.Timestamp("2019-01-01")
TRAIN_END = pd.Timestamp("2023-01-01")


def snapshots(start: str = "2017-12-01", end: str = "2026-12-01") -> pd.DatetimeIndex:
    dates = pd.date_range(start, end, freq="MS")
    return dates[dates.month.isin([6, 12])]


def snapshot_of(dates: pd.Series) -> pd.Series:
    """Latest snapshot on or before each date: transfers from 1 June use the June window, from 1 December the December window."""

    d = pd.to_datetime(dates)
    june = pd.to_datetime(d.dt.year.astype(str) + "-06-01")
    december = pd.to_datetime(d.dt.year.astype(str) + "-12-01")
    previous_december = pd.to_datetime((d.dt.year - 1).astype(str) + "-12-01")
    return pd.Series(np.where(d >= december, december, np.where(d >= june, june, previous_december)), index=dates.index)


# Match-by-match states ------------------------------------------------------------------------------------------------

def league_sources(teams: pd.DataFrame) -> dict[str, str]:
    """Native competition ids of every collected league, including the other official stages of split leagues."""

    collected = set(teams["league"])
    return {source: code for source, code in LEAGUE_OF_SOURCE.items() if code in collected}


def goalkeeper_ids(raw: Path, players: pd.DataFrame) -> set[str]:
    """Players whose main position is goalkeeper, or who played most of their career minutes in goal."""

    m = pq.read_table(raw / "player_matches.parquet", columns=["player_id", "position_id", "minutes_played", "participation_state"]).to_pandas()
    m = m[m["participation_state"].eq("played")]
    main = (m.groupby(["player_id", "position_id"])["minutes_played"].sum().reset_index().sort_values("minutes_played")
            .drop_duplicates("player_id", keep="last"))
    in_goal = set(main.loc[main["position_id"].eq(GOALKEEPER_POSITION_ID), "player_id"].astype(str))
    return in_goal | set(players.loc[players["position"].eq("Goalkeeper"), "player_id"].astype(str))


def load_league_matches(raw: Path, sources: dict[str, str], start: pd.Timestamp, exclude: set[str] = frozenset()) -> pd.DataFrame:
    """League matches of every collected outfield player, with the full-match score of his club next to his on-pitch goals.

    The players in `exclude` (the goalkeepers) are dropped before anything is computed, so they contribute to nothing.
    """

    table = pq.read_table(raw / "player_matches.parquet", columns=MATCH_COLUMNS, filters=[("source_competition_id", "in", list(sources))])
    m = table.to_pandas()
    m = m[~m["is_national_game"].fillna(False).astype(bool) & ~m["player_id"].astype(str).isin(exclude)]
    m["date"] = pd.to_datetime(m["match_date_utc"], utc=True, errors="coerce").dt.tz_localize(None)
    m = m[m["date"].ge(start)].drop_duplicates(["player_id", "game_id"])
    m["league"] = m["source_competition_id"].map(sources)
    m["played"] = m["participation_state"].eq("played") & m["minutes_played"].gt(0)
    m["decision"] = m["participation_state"].isin(SELECTION_STATES)
    m["duration"] = m["match_duration"].fillna(90).clip(lower=90).astype(float)
    m["minutes"] = m["minutes_played"].where(m["played"], 0).astype(float).clip(upper=m["duration"])
    m["gf"] = m["team_goals_on_pitch"].fillna(0).where(m["played"], 0)
    m["ga"] = m["opponent_goals_on_pitch"].fillna(0).where(m["played"], 0)
    # The club's full-match score comes from its players who were on the pitch for the whole match.
    whole = m[m["played"] & m["minutes"].ge(m["duration"] - 1)].groupby(["game_id", "club_id"])[["gf", "ga"]].max()
    any_player = m[m["played"]].groupby(["game_id", "club_id"])[["gf", "ga"]].max()
    score = whole.reindex(any_player.index).fillna(any_player).rename(columns={"gf": "team_gf", "ga": "team_ga"})
    m = m.join(score, on=["game_id", "club_id"])
    m[["team_gf", "team_ga"]] = m[["team_gf", "team_ga"]].fillna(0)
    m["on_gd"] = m["gf"] - m["ga"]
    m["team_gd"] = m["team_gf"] - m["team_ga"]
    keep = ["player_id", "game_id", "date", "league", "club_id", "played", "decision", "minutes", "duration", "on_gd", "team_gd"]
    return m[keep].reset_index(drop=True)


def decision_rows(matches: pd.DataFrame, players: pd.DataFrame) -> pd.DataFrame:
    """League matches where the player was a selection decision, with his age in years on the day of the match and its decimal bin.

    Injured, absent and loaned-out matches are left out, so an injury neither lowers nor ages a player's state. Players without a known
    birth date have no age and no state. Each player carries his group, from his main position on Transfermarkt.
    """

    m = matches[matches["decision"]].copy()
    m["group"] = m["player_id"].map(players.set_index("player_id")["position"].map(MAIN_POSITION_GROUP))
    birth = pd.to_datetime(m["player_id"].map(players.set_index("player_id")["birth_date"]), errors="coerce")
    m["age"] = (m["date"] - birth).dt.days / 365.25
    m = m[m["age"].between(FIRST_AGE, LAST_AGE)].copy()
    m["age_bin"] = (np.floor(m["age"] / AGE_STEP + 1e-9) * AGE_STEP).round(1)
    m["share"] = m["minutes"] / m["duration"]
    m["n90"] = m["minutes"] / 90
    return m.sort_values(["player_id", "date", "game_id"]).reset_index(drop=True)


def age_reference(rows: pd.DataFrame, span: float = AGE_SPAN, prior: float = REFERENCE_PRIOR) -> pd.DataFrame:
    """Expected share of minutes and expected on-pitch goal difference per 90 for each league and decimal age, from every season.

    Each decimal age pools the decisions of the ages within `span` years on each side. The curve of each league is blended with the curve
    of all leagues with the weight of `prior` decisions, so ages that a league rarely fields borrow from the other leagues; the goal
    difference uses the minutes that `prior` decisions bring at that age.
    """

    bins = np.round(np.arange(FIRST_AGE, LAST_AGE + 1e-9, AGE_STEP), 1)
    window = int(round(2 * span / AGE_STEP)) + 1

    def smooth(frame: pd.DataFrame) -> pd.DataFrame:
        sums = frame.groupby("age_bin").agg(decisions=("share", "size"), share=("share", "sum"), gd=("on_gd", "sum"), n90=("n90", "sum"))
        return sums.reindex(bins, fill_value=0).rolling(window, center=True, min_periods=1).sum()

    pooled = smooth(rows)
    pooled_share = pooled["share"] / pooled["decisions"]
    pooled_gd = pooled["gd"] / pooled["n90"]
    prior_90s = prior * pooled["n90"] / pooled["decisions"]
    out = []
    for league, part in rows.groupby("league"):
        own = smooth(part)
        out.append(pd.DataFrame({
            "league": league, "age_bin": bins, "decisions": own["decisions"].to_numpy(),
            "expected_share": ((own["share"] + prior * pooled_share) / (own["decisions"] + prior)).to_numpy(),
            "expected_gd_90": ((own["gd"] + prior_90s * pooled_gd) / (own["n90"] + prior_90s)).to_numpy()}))
    return pd.concat(out, ignore_index=True)


def decayed_sums(values: np.ndarray, start: np.ndarray, memory: float) -> np.ndarray:
    """s[i] = memory * s[i - 1] + values[i], restarting at every row where `start` is True (the first match of each player)."""

    full = lfilter([1.0], [1.0, -memory], values)
    first = np.flatnonzero(start)
    owner = np.cumsum(start) - 1
    carried = np.r_[0.0, full][first]  # the running sum of the previous player, to be removed from this one
    steps = np.arange(len(values)) - first[owner] + 1
    return full - carried[owner] * memory ** steps.astype(float)


def match_states(rows: pd.DataFrame, reference: pd.DataFrame, memory: float = MEMORY, k: float = PRIOR_MATCHES) -> pd.DataFrame:
    """State of every player after each league match where he was a selection decision, carried across clubs and leagues.

    After each decision every running sum keeps `memory` of its value and adds the new match, so a decision weighs half after
    log(0.5) / log(memory) further decisions (about eleven). With M the minutes he played, E the minutes expected for his age in that
    league (expected share x match length), G the on-pitch goal difference minus the expected one for his age (expected per 90 x his
    minutes) and N his minutes in 90s:

    minutes for his age = (M + k e) / (E + k e), where e is the mean expected minutes of a decision, so a player with few decisions
    starts at 1, as much as expected for his age;
    goal difference for his age = (G + k t) / (N + k), where t is his team's goal difference per 90 minus the expected one over the same
    decisions, so a player with few minutes is assumed to be as good as his team.

    `minutes_share` and `goal_difference_90` are the same quantities without the age reference.
    """

    x = rows.merge(reference[["league", "age_bin", "expected_share", "expected_gd_90"]], on=["league", "age_bin"], how="left")
    start = x["player_id"].ne(x["player_id"].shift()).to_numpy()
    expected_minutes = (x["expected_share"] * x["duration"]).to_numpy()
    played = x["played"].to_numpy()
    n90 = x["n90"].to_numpy()
    on_gd = x["on_gd"].to_numpy(float)
    team_90 = (x["team_gd"] / (x["duration"] / 90)).to_numpy()
    expected_gd = x["expected_gd_90"].to_numpy()
    s = {name: decayed_sums(values, start, memory) for name, values in {
        "minutes": x["minutes"].to_numpy(), "expected": expected_minutes, "duration": x["duration"].to_numpy(),
        "gd_excess": np.where(played, on_gd - expected_gd * n90, 0.0), "gd": np.where(played, on_gd, 0.0), "n90": n90,
        "team_excess": team_90 - expected_gd, "team": team_90, "decisions": np.ones(len(x))}.items()}
    e = float(np.mean(expected_minutes))
    x["minutes_for_age"] = (s["minutes"] + k * e) / (s["expected"] + k * e)
    x["minutes_share"] = np.clip(s["minutes"] / s["duration"], 0, 1)  # the running sums are exact up to rounding
    x["goal_difference_for_age"] = (s["gd_excess"] + k * s["team_excess"] / s["decisions"]) / (s["n90"] + k)
    x["goal_difference_90"] = (s["gd"] + k * s["team"] / s["decisions"]) / (s["n90"] + k)
    keep = ["player_id", "game_id", "date", "league", "club_id", "played", "minutes", "on_gd", "group", "age", "expected_share",
            "minutes_for_age", "minutes_share", "goal_difference_for_age", "goal_difference_90"]
    return x[keep]


def monthly_sections(states: pd.DataFrame, months: pd.DatetimeIndex, complete: pd.DataFrame, active_days: int = ACTIVE_DAYS) -> pd.DataFrame:
    """Every active player on the first day of each month, with his state after his last league decision before that day, in the league
    of that decision, ranked against the players of the same league, month and position.

    Active: his last league decision is less than `active_days` days old, in a league complete at the last June or December snapshot, and
    he played league minutes in that period. His group (defender, midfielder or attacker) is his main position on Transfermarkt.
    """

    frames = []
    columns = ["player_id", "league", "club_id", "group", "date", "age", *FEATURE_COLUMNS]
    for month in months:
        w = states[states["date"].lt(month) & states["date"].ge(month - pd.Timedelta(days=active_days))]
        last = w.drop_duplicates("player_id", keep="last")[columns].rename(columns={"date": "last_match"})
        played = w[w["played"]]
        last["minutes_last_year"] = last["player_id"].map(played.groupby("player_id")["minutes"].sum())
        last["decisions_last_year"] = last["player_id"].map(w.groupby("player_id").size())
        last["age"] = last["age"] + (month - last["last_match"]).dt.days / 365.25
        last["month"] = month
        frames.append(last[last["group"].isin(GROUPS) & last["minutes_last_year"].gt(0)])
    s = pd.concat(frames, ignore_index=True)
    s["snapshot"] = snapshot_of(s["month"]).to_numpy()
    s = s.merge(complete[["league", "snapshot"]], on=["league", "snapshot"])
    cell = s.groupby(CELL)
    for column in FEATURE_COLUMNS:
        s[f"{column}_pct"] = cell[column].rank(pct=True)
    for feature in FEATURES:
        value = scaled(s, feature)
        grouped = value.groupby([s[c] for c in CELL])
        s[f"{feature}_z"] = ((value - grouped.transform("mean")) / grouped.transform("std")).fillna(0).clip(-Z_CLIP, Z_CLIP)
    s["average_raw"] = s[[f"{f}_pct" for f in FEATURES]].mean(axis=1)
    s["average_pct"] = s.groupby(CELL)["average_raw"].rank(pct=True)
    s["cell_players"] = s.groupby(CELL)["player_id"].transform("size")
    return s.drop(columns="average_raw").sort_values(["month", "league", "player_id"]).reset_index(drop=True)


def percentile_within(frame: pd.DataFrame, values: pd.Series, reference: pd.DataFrame, reference_values: pd.Series,
                      keys: list[str] = CELL) -> pd.Series:
    """Share of the reference rows of the same cell whose value is at or below each value; NaN when the cell has no reference."""

    ref = reference[keys].assign(value=reference_values.to_numpy(), query=0)
    query = frame[keys].assign(value=values.to_numpy(), query=1, position=np.arange(len(frame)))
    both = pd.concat([ref, query], ignore_index=True)
    both["cell"] = both.groupby(keys, sort=False, dropna=False).ngroup()
    both = both.sort_values(["cell", "value", "query"], kind="mergesort")
    both["below"] = both["query"].eq(0).groupby(both["cell"]).cumsum()
    size = both.loc[both["query"].eq(0)].groupby("cell").size()
    out = both[both["query"].eq(1)]
    share = (out["below"] / out["cell"].map(size)).to_numpy()
    result = np.full(len(frame), np.nan)
    result[out["position"].astype(int).to_numpy()] = share
    return pd.Series(result, index=frame.index)


def scaled(frame: pd.DataFrame, feature: str) -> pd.Series:
    """A metric on the scale where it is standardized: the log for ratios such as minutes for his age."""

    return np.log(frame[feature]) if feature in RATIO_FEATURES else frame[feature]


def times_median(frame: pd.DataFrame, values: pd.Series, reference: pd.DataFrame | None = None,
                 reference_values: pd.Series | None = None) -> pd.Series:
    """The model score as a multiple of the median player of the same league, month and position: exp(score - median score).

    The score is a log-odds, so the difference is a log odds ratio; with positives this rare the odds ratio is a ratio of
    probabilities, and the unknown labelling constant of positive-unlabeled learning and the class weights cancel in it.
    """

    reference = frame if reference is None else reference
    reference_values = values if reference_values is None else reference_values
    median = reference_values.groupby([reference[c] for c in CELL]).median().rename("median")
    joined = frame[CELL].join(median, on=CELL)["median"]
    return np.exp(values - joined.to_numpy())


def match_index(states: pd.DataFrame, sections: pd.DataFrame, coefficients: np.ndarray) -> pd.DataFrame:
    """The index after every league match: the two metrics of the state after the match are standardized against the players of the
    same league and position on the first day of that month, and the model score is placed among theirs, as a percentile and as a
    multiple of the median player. This is the value a scout would read before the player's next match."""

    x = states.copy().reset_index(drop=True)
    x["month"] = x["date"].dt.to_period("M").dt.to_timestamp()
    own = x[["month", "player_id"]].merge(sections[["month", "player_id", "group"]], on=["month", "player_id"], how="left")["group"]
    x["group"] = own.fillna(x["group"]).to_numpy()
    for feature in FEATURES:
        x[f"{feature}_pct"] = percentile_within(x, x[feature], sections, sections[feature])
        value = scaled(sections, feature)
        stats = value.groupby([sections[c] for c in CELL]).agg(["mean", "std"])
        cell = x[CELL].join(stats, on=CELL)
        x[f"{feature}_z"] = ((scaled(x, feature) - cell["mean"]) / cell["std"]).clip(-Z_CLIP, Z_CLIP)
    x["score"] = model_matrix(x) @ coefficients
    reference = pd.Series(model_matrix(sections) @ coefficients, index=sections.index)
    x["index_pct"] = percentile_within(x, x["score"], sections, reference)
    x["times_median"] = times_median(x, x["score"], sections, reference)
    return x


def model_matrix(ranked: pd.DataFrame) -> np.ndarray:
    """The two metrics in standard deviations from the mean of the players of the same league, month and position (minutes for his
    age on the log scale), capped at four, so the model sees how far above his peers a player is, not only how many are below."""

    return ranked[[f"{f}_z" for f in FEATURES]].to_numpy()


# League strength -------------------------------------------------------------------------------------------------------

def club_fixtures(raw: Path) -> pd.DataFrame:
    """Unique club matches of every competition seen in the career logs: the result-based Elo needs cups and continental games too."""

    columns = ["game_id", "match_date_utc", "club_id", "opponent_club_id", "venue", "club_points", "source_competition_id",
               "is_national_game"]
    frames = []
    for batch in pq.ParquetFile(raw / "player_matches.parquet").iter_batches(batch_size=2_000_000, columns=columns):
        f = batch.to_pandas()
        f = f[~f["is_national_game"].fillna(False).astype(bool) & f["club_points"].isin([0, 1, 3])]
        frames.append(f.drop(columns="is_national_game").drop_duplicates(["game_id", "club_id"]))
    f = pd.concat(frames, ignore_index=True).drop_duplicates(["game_id", "club_id"])
    f["date"] = pd.to_datetime(f["match_date_utc"], utc=True, errors="coerce").dt.tz_localize(None)
    return f.dropna(subset=["date", "club_id", "opponent_club_id"]).drop(columns="match_date_utc")


def league_strength(fixtures: pd.DataFrame, dates: pd.DatetimeIndex, leagues: set[str], years: int = 2) -> pd.DataFrame:
    """Bradley-Terry club ratings fitted on the matches of the `years` before each snapshot, averaged by league.

    Only matches between clubs of collected leagues enter the fit, so cup ties against barely observed clubs do not inflate a league.
    A draw counts as half a win. League games are zero-sum inside a league; continental games, domestic cups between collected tiers and
    promoted or relegated clubs place the leagues on one scale. A league's strength is the mean rating of the clubs that played its games
    in the 365 days before the snapshot, in logit units.
    """

    f = fixtures[fixtures["club_id"].ne(fixtures["opponent_club_id"])].drop_duplicates("game_id").copy()
    f["score"] = f["club_points"].map({3: 1.0, 1: 0.5, 0: 0.0})
    f["home"] = np.where(f["venue"].eq("home"), 1.0, np.where(f["venue"].eq("away"), -1.0, 0.0))
    f["league"] = f["source_competition_id"].map(LEAGUE_OF_SOURCE)
    rows = []
    for snapshot in dates:
        w = f[f["date"].ge(snapshot - pd.DateOffset(years=years)) & f["date"].lt(snapshot)]
        league_games = w[w["league"].isin(leagues)]
        members = set(league_games["club_id"]) | set(league_games["opponent_club_id"])
        w = w[w["club_id"].isin(members) & w["opponent_club_id"].isin(members)]
        clubs = pd.Index(pd.unique(np.concatenate([w["club_id"].to_numpy(), w["opponent_club_id"].to_numpy()])))
        n = len(w)
        a, b = clubs.get_indexer(w["club_id"]), clubs.get_indexer(w["opponent_club_id"])
        design = sparse.csr_matrix((np.r_[np.ones(n), -np.ones(n), w["home"].to_numpy()],
                                    (np.r_[np.arange(n), np.arange(n), np.arange(n)], np.r_[a, b, np.full(n, len(clubs))])),
                                   shape=(n, len(clubs) + 1))
        model = LogisticRegression(alpha=1.0, fit_intercept=False, max_iter=3000)
        model.fit(sparse.vstack([design, design]), np.r_[np.ones(n), np.zeros(n)],
                  sample_weight=np.r_[w["score"].to_numpy(), 1 - w["score"].to_numpy()])
        rating = pd.Series(model.coef_[0][:-1], index=clubs)
        recent = league_games[league_games["date"].ge(snapshot - pd.Timedelta(days=365))]
        members_now = pd.concat([recent[["league", "club_id"]],
                                 recent[["league", "opponent_club_id"]].set_axis(["league", "club_id"], axis=1)]).drop_duplicates()
        members_now["rating"] = members_now["club_id"].map(rating)
        rows.append(members_now.groupby("league")["rating"].agg(["mean", "size"]).assign(snapshot=snapshot).reset_index())
    return pd.concat(rows, ignore_index=True).rename(columns={"mean": "league_strength", "size": "league_clubs"})


# Signings --------------------------------------------------------------------------------------------------------------

def network_frame() -> pd.DataFrame:
    frame = pd.DataFrame([vars(c) for c in NETWORK])
    frame["entry"] = pd.to_datetime(frame["entry"])
    return frame


def signings(transfers: pd.DataFrame, players: pd.DataFrame, network: pd.DataFrame, end: pd.Timestamp,
             exclude: set[str] = frozenset()) -> pd.DataFrame:
    """Permanent transfers and loans into any club from 2019 on, labelled as network signings when the club was in the network.
    Transfers of the players in `exclude` (the goalkeepers) are dropped."""

    t = transfers[transfers["transfer_type"].isin(SIGNING_TYPES) & ~transfers["is_pending"].astype(bool)
                  & ~transfers["player_id"].astype(str).isin(exclude)].copy()
    t["date"] = pd.to_datetime(t["transfer_date"].astype(str).str[:10], errors="coerce")
    t = t[t["date"].ge(ANALYSIS_START) & t["date"].le(end) & t["to_club_id"].notna()]
    entry = network.set_index("club_id")["entry"]
    t["network_club"] = t["to_club_id"].map(network.set_index("club_id")["name"])
    t["in_network"] = t["network_club"].notna() & t["date"].ge(t["to_club_id"].map(entry))
    # Moves between network clubs are not recruitment from the market.
    t["intra_network"] = t["from_club_id"].isin(entry.index) & t["to_club_id"].isin(entry.index)
    birth = players.set_index("player_id")["birth_date"]
    t["age"] = ((t["date"] - pd.to_datetime(t["player_id"].map(birth))).dt.days / 365.25).fillna(t["age"])
    t["snapshot"] = snapshot_of(t["date"])
    t["month"] = t["date"].dt.to_period("M").dt.to_timestamp()
    t["to_league"] = t["to_competition_id"].map(LEAGUE_OF_SOURCE).fillna(t["to_competition_id"])
    t["from_league"] = t["from_competition_id"].map(LEAGUE_OF_SOURCE).fillna(t["from_competition_id"])
    t["season"] = t["date"].dt.year - t["date"].dt.month.lt(6).astype(int)
    return t.sort_values("date").drop_duplicates("transfer_id").reset_index(drop=True)


def comparison_set(s: pd.DataFrame) -> pd.DataFrame:
    """Network signings and the signings of the other clubs in the same destination competition and season."""

    net = s[s["in_network"] & ~s["intra_network"]]
    cells = net[["to_competition_id", "season", "to_club_id"]].dropna(subset=["to_competition_id"]).drop_duplicates()
    others = s[~s["network_club"].notna() & ~s["intra_network"] & s["to_competition_id"].notna()].merge(
        cells[["to_competition_id", "season"]].drop_duplicates(), on=["to_competition_id", "season"])
    # Each comparison signing is attached to every network club that recruited in that cell.
    others = others.merge(cells.rename(columns={"to_club_id": "network_club_id"}), on=["to_competition_id", "season"])
    net = net.assign(network_club_id=net["to_club_id"])
    out = pd.concat([net.assign(group_label="network"), others.assign(group_label="others")], ignore_index=True)
    names = network_frame().set_index("club_id")["name"]
    out["network_name"] = out["network_club_id"].map(names)
    return out


LEAGUE_TIERS = {1, 2, 3, 4, 5}


def attach_origin(sign: pd.DataFrame, raw: Path, complete: pd.DataFrame) -> pd.DataFrame:
    """The league of the player's last selection decision (played, in squad or not in squad) in a domestic league of any tier,
    collected or not, in the 365 days before the month of the transfer: the league where the index places him on the first day of that
    month. The signing is evaluable when that league is complete at the last June or December snapshot."""

    ids = sign["player_id"].astype(str).unique().tolist()
    columns = ["player_id", "game_id", "source_competition_id", "competition_type_id", "is_national_game", "match_date_utc",
               "minutes_played", "participation_state", "club_id"]
    m = pq.read_table(raw / "player_matches.parquet", columns=columns, filters=[("player_id", "in", ids)]).to_pandas()
    m = m[~m["is_national_game"].fillna(False).astype(bool) & m["competition_type_id"].isin(LEAGUE_TIERS)
          & m["participation_state"].isin(SELECTION_STATES)]
    m["date"] = pd.to_datetime(m["match_date_utc"], utc=True, errors="coerce").dt.tz_localize(None)
    m["minutes"] = m["minutes_played"].where(m["participation_state"].eq("played"), 0).fillna(0)
    m["league"] = m["source_competition_id"].map(LEAGUE_OF_SOURCE).fillna(m["source_competition_id"])
    pairs = sign[["player_id", "month"]].drop_duplicates()
    w = pairs.merge(m[["player_id", "date", "league", "minutes", "club_id"]], on="player_id")
    w = w[w["date"].ge(w["month"] - pd.Timedelta(days=365)) & w["date"].lt(w["month"])].sort_values("date")
    last = w.drop_duplicates(["player_id", "month"], keep="last")[["player_id", "month", "league", "club_id"]]
    last = last.rename(columns={"league": "origin_league", "club_id": "origin_club_id"})
    totals = w.groupby(["player_id", "month", "league"]).agg(origin_minutes=("minutes", "sum"), origin_games=("date", "size"))
    last = last.join(totals, on=["player_id", "month", "origin_league"])
    out = sign.merge(last, on=["player_id", "month"], how="left")
    done = complete.assign(evaluable=True).rename(columns={"league": "origin_league"})[["origin_league", "snapshot", "evaluable"]]
    out = out.merge(done, on=["origin_league", "snapshot"], how="left")
    out["evaluable"] = out["evaluable"].fillna(False).astype(bool)
    out["origin_minutes"] = out["origin_minutes"].fillna(0)
    return out


# Positive-unlabeled learning -------------------------------------------------------------------------------------------

def fit_pu(ranked: pd.DataFrame, positive: pd.Series, alpha: float) -> LogisticRegression:
    """Non-traditional classifier of Elkan and Noto (2008): labelled positives against all other rows, one model for every position.

    Under the selected-completely-at-random assumption P(labelled | x) = c P(positive | x), so ranking by the classifier ranks by the
    probability of being a network-type player without treating unlabelled players as negatives.
    """

    model = LogisticRegression(alpha=alpha, class_weight="balanced", max_iter=2000)
    return model.fit(model_matrix(ranked), positive.to_numpy().astype(int))


def score(ranked: pd.DataFrame, model: LogisticRegression) -> pd.Series:
    return pd.Series(model.decision_function(model_matrix(ranked)), index=ranked.index)


def cell_percentile(ranked: pd.DataFrame, values: pd.Series) -> pd.Series:
    return values.groupby([ranked[c] for c in CELL]).rank(pct=True)


def pu_auc(ranked: pd.DataFrame, positive: pd.Series, values: pd.Series) -> float:
    """AUC of labelled positives against all other rows; under SCAR it is an affine function of the true AUC (Menon et al., 2015)."""

    ok = values.notna()
    return roc_auc_score(positive[ok].astype(int), values[ok])


def bootstrap_share(flags: pd.Series, clusters: pd.Series, draws: int = 2000, seed: int = 7) -> tuple[float, float, float]:
    """Share of True flags with a 95% interval from resampling players (clusters) with replacement."""

    frame = pd.DataFrame({"flag": flags.astype(float).to_numpy(), "cluster": clusters.to_numpy()})
    by = frame.groupby("cluster")["flag"].agg(["sum", "size"])
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, len(by), size=(draws, len(by)))
    shares = by["sum"].to_numpy()[idx].sum(axis=1) / by["size"].to_numpy()[idx].sum(axis=1)
    return float(frame["flag"].mean()), float(np.quantile(shares, 0.025)), float(np.quantile(shares, 0.975))


def bootstrap_difference(a: pd.DataFrame, b: pd.DataFrame, column: str, draws: int = 2000, seed: int = 7) -> tuple[float, float, float]:
    """Difference of shares between two sets of signings, resampling players within each set."""

    rng = np.random.default_rng(seed)
    out = []
    for frame in (a, b):
        by = frame.groupby("player_id")[column].agg(["sum", "size"])
        idx = rng.integers(0, len(by), size=(draws, len(by)))
        out.append(by["sum"].to_numpy()[idx].sum(axis=1) / by["size"].to_numpy()[idx].sum(axis=1))
    diff = out[0] - out[1]
    return float(a[column].mean() - b[column].mean()), float(np.quantile(diff, 0.025)), float(np.quantile(diff, 0.975))


# Coverage ---------------------------------------------------------------------------------------------------------------

def roster_coverage(rosters: pd.DataFrame, status: pd.DataFrame) -> pd.DataFrame:
    """Share of each league season's roster players whose career match log is collected."""

    done = set(status.loc[status["matches_ok"].fillna(False).astype(bool), "player_id"].astype(str))
    r = rosters.assign(collected=rosters["player_id"].astype(str).isin(done))
    return r.groupby(["league", "season_id"]).agg(players=("player_id", "nunique"), collected=("collected", "mean")).reset_index()


def complete_cells(coverage: pd.DataFrame, skipped: pd.DataFrame, dates: pd.DatetimeIndex, threshold: float = 0.97) -> pd.DataFrame:
    """League and snapshot pairs whose window is fully observed.

    A June window of year T runs from June T-1 to May T: season ids T-2 and T-1 (in calendar-year leagues id Y is season Y+1). A December
    window runs from December T-1 to November T: ids T-1 and T. Every needed id inside the catalog must be collected for at least
    `threshold` of its roster players; ids the source does not serve (future calendar seasons) are not needed.
    """

    gone = set(zip(skipped.get("league", []), skipped.get("season_id", [])))
    rows = []
    for league, (_, sources) in LEAGUES.items():
        catalog = sorted({s for _, _, r in sources for s in r})
        cov = coverage[coverage["league"].eq(league)].set_index("season_id")["collected"]
        for snapshot in dates:
            t = snapshot.year
            needed = [t - 1, t] if snapshot.month == 12 else [t - 2, t - 1]
            needed = [y for y in needed if y <= catalog[-1] and (league, y) not in gone and not (y >= t and y not in cov.index)]
            ok = bool(needed) and min(needed) >= catalog[0] and all(y in cov.index and cov[y] >= threshold for y in needed)
            rows.append({"league": league, "snapshot": snapshot, "complete": ok})
    return pd.DataFrame(rows)


# Index and evaluation ---------------------------------------------------------------------------------------------------

def cross_fitted_index(ranked: pd.DataFrame, positive: pd.Series, alpha: float, folds: int = 5, seed: int = 7) -> tuple[pd.Series, pd.Series]:
    """Index percentile of every row. The labelled players are split into folds; every row of a labelled player, at any month, gets the
    percentile from the model of the fold that left him out, and the rows of the other players get the mean percentile of the fold
    models. Also returns the positive-unlabeled AUC of each fold."""

    labelled = pd.Series(ranked["player_id"].to_numpy()[positive.to_numpy()]).unique()
    rng = np.random.default_rng(seed)
    fold_of = dict(zip(rng.permutation(labelled), np.arange(len(labelled)) % folds))
    fold = ranked["player_id"].map(fold_of)
    total, result, aucs = pd.Series(0.0, index=ranked.index), pd.Series(np.nan, index=ranked.index), []
    for k in range(folds):
        held = fold.eq(k)
        labels = positive & ~held
        values = score(ranked, fit_pu(ranked, labels, alpha))
        pct = cell_percentile(ranked, values)
        result[held] = pct[held]
        total += pct
        test = positive & held
        aucs.append(pu_auc(ranked[~labels], test[~labels], values[~labels]))
    return result.fillna(total / folds), pd.Series(aucs)


def select_alpha(ranked: pd.DataFrame, positive: pd.Series, grid: list[float]) -> pd.DataFrame:
    rows = []
    for alpha in grid:
        _, aucs = cross_fitted_index(ranked, positive, alpha)
        rows.append({"alpha": alpha, "pu_auc": aucs.mean(), "pu_auc_sd": aucs.std()})
    return pd.DataFrame(rows)


def share_table(frame: pd.DataFrame, flags: list[str], by: str = "set") -> pd.DataFrame:
    """Share of signings flagged, network against others, with bootstrap intervals and the difference between them."""

    rows = []
    for name, part in frame.groupby(by, sort=False):
        net, oth = part[part["group_label"].eq("network")], part[part["group_label"].eq("others")]
        for flag in flags:
            row = {by: name, "measure": flag, "network_n": len(net), "others_n": len(oth)}
            for label, sub in [("network", net), ("others", oth)]:
                row[label], row[f"{label}_low"], row[f"{label}_high"] = bootstrap_share(sub[flag], sub["player_id"]) if len(sub) else (np.nan,) * 3
            if len(net) and len(oth):
                row["difference"], row["difference_low"], row["difference_high"] = bootstrap_difference(net, oth, flag)
                row["ratio"] = row["network"] / row["others"] if row["others"] else np.nan
            rows.append(row)
    return pd.DataFrame(rows)


def capture_curve(frame: pd.DataFrame, column: str, tops: list[float]) -> pd.DataFrame:
    """Share of signings at or above each top share of their origin league (5% means percentile 0.95), network against others."""

    rows = []
    for top in tops:
        flag = frame[column].fillna(0).ge(1 - top)
        for label in ["network", "others"]:
            part = frame["group_label"].eq(label)
            share, low, high = bootstrap_share(flag[part], frame.loc[part, "player_id"])
            rows.append({"top": top, "group_label": label, "share": share, "low": low, "high": high})
    return pd.DataFrame(rows)
