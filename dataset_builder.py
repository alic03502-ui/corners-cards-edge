
"""Build a clean historical dataset for Corners & Cards Edge.

This module joins stored match information with stored statistics.

It does not:
- Make API requests.
- Train prediction models.
- Convert missing statistics into zero.

Missing target values remain None.
"""

from typing import Any, Dict, List, Optional

from data_manager import get_connection


METRICS = ("corners", "yellow_cards")
PERIODS = ("full", "first_half")
SIDES = ("total", "home", "away")


def _empty_targets() -> Dict[str, Optional[float]]:
    """Create all 12 target fields with missing values."""

    targets = {}

    for metric in METRICS:
        for period in PERIODS:
            for side in SIDES:
                field = f"{metric}_{period}_{side}"
                targets[field] = None

    return targets


def _to_number(value: Any) -> Optional[float]:
    """Convert valid numeric values without inventing data."""

    if value is None or isinstance(value, bool):
        return None

    try:
        number = float(value)

        if number < 0:
            return None

        return number

    except (TypeError, ValueError):
        return None


def build_historical_dataset(
    limit: Optional[int] = None,
) -> List[Dict[str, Any]]:
    """Return one dataset row per historical match."""

    if limit is not None and limit < 1:
        raise ValueError("limit must be a positive integer.")

    with get_connection() as connection:

        query = """
            SELECT
                fixture_id,
                match_date,
                league,
                season,
                home_team,
                away_team,
                status
            FROM historical_matches
            ORDER BY match_date ASC
        """

        params = ()

        if limit is not None:
            query += " LIMIT ?"
            params = (limit,)

        match_rows = connection.execute(
            query,
            params,
        ).fetchall()

        statistic_rows = connection.execute("""
            SELECT
                fixture_id,
                period,
                metric_name,
                home_value,
                away_value
            FROM match_statistics
        """).fetchall()

    dataset = {}

    # Create the base match records.
    for row in match_rows:

        match = dict(row)

        fixture_id = str(match["fixture_id"])

        dataset[fixture_id] = {
            "fixture_id": fixture_id,
            "match_date": match["match_date"],
            "league": match["league"],
            "season": match["season"],
            "home_team": match["home_team"],
            "away_team": match["away_team"],
            "status": match["status"],
            **_empty_targets(),
        }

    # Attach available statistics to their matches.
    for row in statistic_rows:

        fixture_id = str(row["fixture_id"])

        if fixture_id not in dataset:
            continue

        metric = str(row["metric_name"]).strip().lower()
        period = str(row["period"]).strip().lower()

        if metric not in METRICS:
            continue

        if period not in PERIODS:
            continue

        home = _to_number(row["home_value"])
        away = _to_number(row["away_value"])

        prefix = f"{metric}_{period}"

        dataset[fixture_id][f"{prefix}_home"] = home
        dataset[fixture_id][f"{prefix}_away"] = away

        # A total is available only when both team values exist.
        if home is not None and away is not None:
            dataset[fixture_id][f"{prefix}_total"] = (
                home + away
            )

    return list(dataset.values())


def get_dataset_summary(
    dataset: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Summarize match and target coverage in a dataset."""

    if dataset is None:
        dataset = build_historical_dataset()

    summary = {
        "matches": len(dataset),
        "targets": {},
    }

    for metric in METRICS:
        for period in PERIODS:
            for side in SIDES:

                field = f"{metric}_{period}_{side}"

                available = sum(
                    1
                    for row in dataset
                    if row.get(field) is not None
                )

                summary["targets"][field] = {
                    "available": available,
                    "missing": len(dataset) - available,
                }

    return summary
