
"""Statistical prediction engine for corners and yellow cards.

No machine-learning training is used.
Calculations use completed historical matches and stored match statistics.
Missing statistics remain missing; they are never treated as zero.
"""

import math
import re
from collections import defaultdict
from datetime import datetime

from data_manager import get_connection


METRICS = ("corners", "yellow_cards")
PERIODS = ("full", "first_half")
SIDES = ("total", "home", "away")

COMPLETED = {
    "finished", "complete", "completed", "ft", "full time",
    "full_time", "match finished", "ended", "aet",
    "after extra time", "penalties", "pen",
}


def _team_key(value):
    return re.sub(r"\s+", " ", str(value or "").strip().lower())


def _number(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        result = float(value)
        return result if result >= 0 else None
    except (TypeError, ValueError):
        return None


def _date_key(value):
    """Normalize dates to sortable YYYY-MM-DD strings."""
    if not value:
        return ""
    text = str(value).strip()
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).date().isoformat()
    except ValueError:
        return text[:10]


def _weighted_average(items):
    """Items are (value, weight) pairs."""
    valid = [(v, w) for v, w in items if v is not None and w > 0]
    if not valid:
        return None
    return sum(v * w for v, w in valid) / sum(w for _, w in valid)


def _recent_weight(index):
    """Newest observation receives the highest weight."""
    return 1.0 / (1.0 + 0.12 * index)


def _load_database():
    """Load all stored matches and statistics, not just the latest 500."""
    with get_connection() as connection:
        matches = connection.execute("""
            SELECT fixture_id, match_date, league, home_team,
                   away_team, status
            FROM historical_matches
            ORDER BY match_date ASC
        """).fetchall()

        stats = connection.execute("""
            SELECT fixture_id, period, metric_name,
                   home_value, away_value
            FROM match_statistics
        """).fetchall()

    match_by_id = {str(row["fixture_id"]): dict(row) for row in matches}
    stats_by_id = defaultdict(dict)

    for row in stats:
        fixture_id = str(row["fixture_id"])
        metric = str(row["metric_name"] or "").strip().lower()
        period = str(row["period"] or "").strip().lower()

        if metric not in METRICS or period not in PERIODS:
            continue

        stats_by_id[fixture_id][(metric, period)] = {
            "home": _number(row["home_value"]),
            "away": _number(row["away_value"]),
        }

    records = []

    for fixture_id, match in match_by_id.items():
        status = str(match.get("status") or "").strip().lower()
        if status not in COMPLETED:
            continue

        home = _team_key(match.get("home_team"))
        away = _team_key(match.get("away_team"))
        match_date = _date_key(match.get("match_date"))

        if not home or not away or not match_date:
            continue

        records.append({
            "fixture_id": fixture_id,
            "date": match_date,
            "league": match.get("league") or "Unknown",
            "home": home,
            "away": away,
            "stats": stats_by_id.get(fixture_id, {}),
        })

    return records


def _team_observations(records, team, metric, period, before_date):
    """Return a team's prior for/against observations with venue labels."""
    observations = []

    for match in records:
        if match["date"] >= before_date:
            continue

        stat = match["stats"].get((metric, period))
        if not stat:
            continue

        home_value = stat["home"]
        away_value = stat["away"]

        if match["home"] == team:
            if home_value is not None and away_value is not None:
                observations.append({
                    "date": match["date"],
                    "venue": "home",
                    "for": home_value,
                    "against": away_value,
                    "opponent": match["away"],
                    "fixture_id": match["fixture_id"],
                })

        elif match["away"] == team:
            if home_value is not None and away_value is not None:
                observations.append({
                    "date": match["date"],
                    "venue": "away",
                    "for": away_value,
                    "against": home_value,
                    "opponent": match["home"],
                    "fixture_id": match["fixture_id"],
                })

    observations.sort(key=lambda item: item["date"], reverse=True)
    return observations


def _profile(observations, venue=None, limit=10):
    selected = [
        item for item in observations
        if venue is None or item["venue"] == venue
    ][:limit]

    for_values = [
        (item["for"], _recent_weight(i))
        for i, item in enumerate(selected)
    ]
    against_values = [
        (item["against"], _recent_weight(i))
        for i, item in enumerate(selected)
    ]

    return {
        "matches": len(selected),
        "for_avg": _weighted_average(for_values),
        "against_avg": _weighted_average(against_values),
    }


def _estimate_team_value(own, opponent, own_venue, opponent_venue):
    """Blend team's production with opponent's concession rate."""
    own_specific = _profile(own, venue=own_venue, limit=10)
    opp_specific = _profile(opponent, venue=opponent_venue, limit=10)
    own_overall = _profile(own, limit=10)
    opp_overall = _profile(opponent, limit=10)

    own_for = own_specific["for_avg"]
    opp_against = opp_specific["against_avg"]

    # Use venue split when it has enough evidence; otherwise overall form.
    if own_specific["matches"] < 3:
        own_for = own_overall["for_avg"]
    if opp_specific["matches"] < 3:
        opp_against = opp_overall["against_avg"]

    components = [v for v in (own_for, opp_against) if v is not None]
    if not components:
        return None

    return sum(components) / len(components)


def _dispersion(records, metric, period, before_date):
    """Estimate negative-binomial overdispersion from historical totals."""
    values = []

    for match in records:
        if match["date"] >= before_date:
            continue
        stat = match["stats"].get((metric, period))
        if not stat:
            continue
        h, a = stat["home"], stat["away"]
        if h is not None and a is not None:
            values.append(h + a)

    if len(values) < 10:
        return 0.0

    mean = sum(values) / len(values)
    if mean <= 0:
        return 0.0

    variance = sum((x - mean) ** 2 for x in values) / (len(values) - 1)
    return max(0.0, (variance - mean) / (mean * mean))


def _poisson_cdf(k, mean):
    if k < 0:
        return 0.0
    if mean <= 0:
        return 1.0
    p = math.exp(-mean)
    total = p
    for n in range(1, k + 1):
        p *= mean / n
        total += p
    return min(1.0, max(0.0, total))


def _negative_binomial_cdf(k, mean, alpha):
    if k < 0:
        return 0.0
    if mean <= 0:
        return 1.0
    size = 1.0 / alpha
    p = size / (size + mean)
    q = 1.0 - p
    probability = p ** size
    total = probability
    for n in range(1, k + 1):
        probability *= ((n - 1 + size) / n) * q
        total += probability
    return min(1.0, max(0.0, total))


def market_probabilities(expected, alpha, line):
    """Calculate probabilities for integer event counts."""
    mean = max(0.0, float(expected))
    cutoff = math.floor(float(line))

    if alpha > 1e-9:
        under = _negative_binomial_cdf(cutoff, mean, alpha)
        distribution = "Negative Binomial"
    else:
        under = _poisson_cdf(cutoff, mean)
        distribution = "Poisson"

    over = 1.0 - under
    return {
        "line": float(line),
        "over": over,
        "under": under,
        "over_fair_odds": (1.0 / over) if over > 0 else None,
        "under_fair_odds": (1.0 / under) if under > 0 else None,
        "distribution": distribution,
    }


def _head_to_head(records, home, away, metric, period, before_date):
    matches = []

    for match in records:
        if match["date"] >= before_date:
            continue
        if {match["home"], match["away"]} != {home, away}:
            continue

        stat = match["stats"].get((metric, period))
        if not stat:
            continue

        h, a = stat["home"], stat["away"]
        if h is None or a is None:
            continue

        matches.append({
            "date": match["date"],
            "total": h + a,
            "home_team_value": h if match["home"] == home else a,
            "away_team_value": a if match["home"] == home else h,
        })

    matches.sort(key=lambda x: x["date"], reverse=True)
    matches = matches[:10]

    if not matches:
        return {"matches": 0, "average_total": None}

    return {
        "matches": len(matches),
        "average_total": round(
            sum(x["total"] for x in matches) / len(matches), 2
        ),
    }


def analyze_fixture(home_team, away_team, kickoff_date):
    """Return expected counts, probabilities metadata and evidence."""
    if not home_team or not away_team:
        raise ValueError("Both team names are required.")

    before_date = _date_key(kickoff_date)
    if not before_date:
        raise ValueError("A valid fixture date is required.")

    home_key = _team_key(home_team)
    away_key = _team_key(away_team)
    records = _load_database()

    home_history = {
        (metric, period): _team_observations(
            records, home_key, metric, period, before_date
        )
        for metric in METRICS for period in PERIODS
    }
    away_history = {
        (metric, period): _team_observations(
            records, away_key, metric, period, before_date
        )
        for metric in METRICS for period in PERIODS
    }

    predictions = {}
    evidence = {}
    warnings = []

    for metric in METRICS:
        for period in PERIODS:
            home_obs = home_history[(metric, period)]
            away_obs = away_history[(metric, period)]

            expected_home = _estimate_team_value(
                home_obs, away_obs, "home", "away"
            )
            expected_away = _estimate_team_value(
                away_obs, home_obs, "away", "home"
            )

            if expected_home is None or expected_away is None:
                for side in SIDES:
                    key = f"{metric}_{period}_{side}"
                    predictions[key] = {
                        "status": "insufficient_data",
                        "expected": None,
                        "alpha": 0.0,
                        "sample_home": len(home_obs),
                        "sample_away": len(away_obs),
                    }
                warnings.append(
                    f"Insufficient {metric} {period} statistics for "
                    f"{home_team} vs {away_team}."
                )
                continue

            expected_total = expected_home + expected_away
            alpha = _dispersion(records, metric, period, before_date)

            values = {
                "home": expected_home,
                "away": expected_away,
                "total": expected_total,
            }

            for side, expected in values.items():
                key = f"{metric}_{period}_{side}"
                predictions[key] = {
                    "status": "calculated",
                    "expected": round(max(0.0, expected), 2),
                    "alpha": alpha,
                    "sample_home": len(home_obs),
                    "sample_away": len(away_obs),
                }

            evidence[f"{metric}_{period}"] = {
                "home_team_recent_matches": len(home_obs),
                "away_team_recent_matches": len(away_obs),
                "home_team_last10_for": _profile(home_obs)["for_avg"],
                "home_team_last10_against": _profile(home_obs)["against_avg"],
                "away_team_last10_for": _profile(away_obs)["for_avg"],
                "away_team_last10_against": _profile(away_obs)["against_avg"],
                "home_team_home_split": _profile(home_obs, "home"),
                "away_team_away_split": _profile(away_obs, "away"),
                "head_to_head": _head_to_head(
                    records, home_key, away_key, metric, period, before_date
                ),
            }

    total_sample = min(
        len(home_history[("corners", "full")]),
        len(away_history[("corners", "full")]),
    )

    if total_sample < 5:
        reliability = "Insufficient"
    elif total_sample < 8:
        reliability = "Limited"
    else:
        reliability = "Better sample — still unvalidated"

    return {
        "home_team": home_team,
        "away_team": away_team,
        "kickoff_date": before_date,
        "historical_matches_in_database": len(records),
        "reliability": reliability,
        "predictions": predictions,
        "evidence": evidence,
        "warnings": warnings,
    }
