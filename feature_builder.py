
"""Build leakage-safe historical features for model training.

Only matches with an earlier match_date are used as historical
form when building features for a target match.

Matches with the same date are excluded from one another to avoid
accidental leakage when kickoff times are unavailable.
"""

from typing import Any, Dict, List, Optional

from dataset_builder import build_historical_dataset


METRICS = ("corners", "yellow_cards")
PERIODS = ("full", "first_half")
WINDOW = 5


def _number(value: Any) -> Optional[float]:
    """Return a valid non-negative number or None."""

    if value is None or isinstance(value, bool):
        return None

    try:
        result = float(value)

        if result < 0:
            return None

        return result

    except (TypeError, ValueError):
        return None


def _team_values(
    match: Dict[str, Any],
    team_side: str,
    metric: str,
    period: str,
):
    """Return a team's statistic for and against in one match."""

    prefix = f"{metric}_{period}"

    if team_side == "home":
        own = _number(match.get(f"{prefix}_home"))
        against = _number(match.get(f"{prefix}_away"))

    else:
        own = _number(match.get(f"{prefix}_away"))
        against = _number(match.get(f"{prefix}_home"))

    return own, against


def _average(values: List[float]) -> Optional[float]:
    """Calculate an average when values are available."""

    if not values:
        return None

    return sum(values) / len(values)


def _build_team_history(
    matches: List[Dict[str, Any]],
) -> Dict[str, List[Dict[str, Any]]]:
    """Index previous match records by team."""

    history = {}

    for match in matches:

        match_date = match.get("match_date")

        if not match_date:
            continue

        for side in ("home", "away"):

            team = match.get(f"{side}_team")

            if not team:
                continue

            team_key = str(team).strip().lower()

            if not team_key:
                continue

            history.setdefault(team_key, []).append({
                "date": str(match_date),
                "match": match,
                "side": side,
            })

    for team_matches in history.values():
        team_matches.sort(key=lambda item: item["date"])

    return history


def _team_features(
    previous_matches: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """Calculate previous-five-match form features."""

    features = {}

    for metric in METRICS:
        for period in PERIODS:

            own_values = []
            against_values = []

            # Use only the most recent five team appearances.
            recent = previous_matches[-WINDOW:]

            for item in recent:

                own, against = _team_values(
                    item["match"],
                    item["side"],
                    metric,
                    period,
                )

                if own is not None:
                    own_values.append(own)

                if against is not None:
                    against_values.append(against)

            prefix = f"{metric}_{period}"

            features[f"{prefix}_for_avg5"] = (
                _average(own_values)
            )

            features[f"{prefix}_against_avg5"] = (
                _average(against_values)
            )

            features[f"{prefix}_for_count5"] = len(
                own_values
            )

            features[f"{prefix}_against_count5"] = len(
                against_values
            )

    return features


def build_training_dataset(
    matches: Optional[List[Dict[str, Any]]] = None,
) -> List[Dict[str, Any]]:
    """Build historical training rows with past-only team features."""

    if matches is None:
        matches = build_historical_dataset()

    matches = sorted(
        matches,
        key=lambda item: str(item.get("match_date") or ""),
    )

    team_history = _build_team_history(matches)

    training_rows = []

    for match in matches:

        match_date = match.get("match_date")
        home_team = match.get("home_team")
        away_team = match.get("away_team")

        if not match_date or not home_team or not away_team:
            continue

        home_key = str(home_team).strip().lower()
        away_key = str(away_team).strip().lower()

        # Strictly earlier dates only. Same-date matches are excluded.
        home_previous = [
            item
            for item in team_history.get(home_key, [])
            if item["date"] < str(match_date)
        ]

        away_previous = [
            item
            for item in team_history.get(away_key, [])
            if item["date"] < str(match_date)
        ]

        row = dict(match)

        home_features = _team_features(home_previous)
        away_features = _team_features(away_previous)

        for name, value in home_features.items():
            row[f"home_{name}"] = value

        for name, value in away_features.items():
            row[f"away_{name}"] = value

        row["home_previous_matches"] = len(home_previous)
        row["away_previous_matches"] = len(away_previous)

        training_rows.append(row)

    return training_rows


def get_training_summary(
    rows: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Summarize the generated training dataset."""

    if rows is None:
        rows = build_training_dataset()

    return {
        "training_rows": len(rows),
        "feature_count": (
    sum(
        1
        for key in rows[0]
        if key.endswith(("_avg5", "_count5"))
        or key in {
            "home_previous_matches",
            "away_previous_matches",
        }
    )
    if rows else 0
),
        "matches_with_home_history": sum(
            1
            for row in rows
            if row.get("home_previous_matches", 0) > 0
        ),
        "matches_with_away_history": sum(
            1
            for row in rows
            if row.get("away_previous_matches", 0) > 0
        ),
        }
