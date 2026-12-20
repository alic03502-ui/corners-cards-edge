
"""Chronological walk-forward backtesting for Corners & Cards Edge.

Each test match is evaluated using completed matches from strictly
earlier dates. Same-day matches are excluded to avoid data leakage.

This module evaluates the existing statistical approach. It does not
train or modify the prediction model.
"""

from collections import defaultdict
from datetime import datetime
import math

from statistical_engine import (
    METRICS,
    PERIODS,
    _load_database,
    _team_observations,
    _estimate_team_value,
    _global_baseline,
    _dispersion,
)
from outcome_markets import outcome_probabilities


MINIMUM_PRIOR_MATCHES = 5


def _date_key(value):
    if not value:
        return ""

    try:
        return datetime.fromisoformat(
            str(value).replace("Z", "+00:00")
        ).date().isoformat()
    except ValueError:
        return str(value)[:10]


def _brier_score(probabilities, actual):
    """Multiclass Brier score; lower is better."""
    labels = ("1", "X", "2")

    return sum(
        (probabilities[label] - (1.0 if label == actual else 0.0)) ** 2
        for label in labels
    )


def _predict_match(records, match, metric, period):
    """Estimate a historical match using strictly earlier records."""
    cutoff = match["date"]

    home_obs = _team_observations(
        records, match["home"], metric, period, cutoff
    )
    away_obs = _team_observations(
        records, match["away"], metric, period, cutoff
    )

    expected_home = _estimate_team_value(
        home_obs, away_obs, "home", "away"
    )
    expected_away = _estimate_team_value(
        away_obs, home_obs, "away", "home"
    )

    baseline = _global_baseline(
        records, metric, period, cutoff
    )

    if expected_home is None or expected_away is None:
        if baseline["matches"] < MINIMUM_PRIOR_MATCHES:
            return None

        if expected_home is None:
            expected_home = baseline["home_avg"]

        if expected_away is None:
            expected_away = baseline["away_avg"]

    if expected_home is None or expected_away is None:
        return None

    alpha = _dispersion(
        records, metric, period, cutoff
    )

    return {
        "home": max(0.0, float(expected_home)),
        "away": max(0.0, float(expected_away)),
        "alpha": max(0.0, float(alpha)),
        "home_sample": len(home_obs),
        "away_sample": len(away_obs),
        "baseline_sample": baseline["matches"],
    }


def run_backtest(minimum_prior_matches=MINIMUM_PRIOR_MATCHES):
    """Run a chronological backtest across all available markets."""

    global MINIMUM_PRIOR_MATCHES
    MINIMUM_PRIOR_MATCHES = max(5, int(minimum_prior_matches))

    records = _load_database()

    if not records:
        return {
            "success": False,
            "message": "No completed historical matches are available.",
            "matches_loaded": 0,
            "candidate_matches": 0,
            "markets": {},
        }

    # Group records by date. A match is tested only after all
    # earlier dates have been made available as historical data.
    dates = sorted({
        record["date"] for record in records
        if record.get("date")
    })

    results = {
        f"{metric}_{period}": {
            "metric": metric,
            "period": period,
            "tested": 0,
            "skipped": 0,
            "home_absolute_errors": [],
            "away_absolute_errors": [],
            "total_absolute_errors": [],
            "brier_scores": [],
            "correct_1x2": 0,
        }
        for metric in METRICS
        for period in PERIODS
    }

    date_set = set(dates)

    for test_date in dates:
        # Only strictly earlier dates are eligible as history.
        prior_records = [
            record for record in records
            if record["date"] < test_date
        ]

        test_matches = [
            record for record in records
            if record["date"] == test_date
        ]

        for match in test_matches:
            for metric in METRICS:
                for period in PERIODS:
                    key = f"{metric}_{period}"
                    bucket = results[key]

                    actual = match["stats"].get((metric, period))

                    if not actual:
                        bucket["skipped"] += 1
                        continue

                    actual_home = actual.get("home")
                    actual_away = actual.get("away")

                    if actual_home is None or actual_away is None:
                        bucket["skipped"] += 1
                        continue

                    prediction = _predict_match(
                        prior_records,
                        match,
                        metric,
                        period,
                    )

                    if prediction is None:
                        bucket["skipped"] += 1
                        continue

                    predicted_home = prediction["home"]
                    predicted_away = prediction["away"]
                    predicted_total = predicted_home + predicted_away

                    actual_total = actual_home + actual_away

                    bucket["home_absolute_errors"].append(
                        abs(predicted_home - actual_home)
                    )
                    bucket["away_absolute_errors"].append(
                        abs(predicted_away - actual_away)
                    )
                    bucket["total_absolute_errors"].append(
                        abs(predicted_total - actual_total)
                    )

                    probabilities = outcome_probabilities(
                        home_mean=predicted_home,
                        away_mean=predicted_away,
                        alpha=prediction["alpha"],
                    )

                    if actual_home > actual_away:
                        actual_outcome = "1"
                    elif actual_home == actual_away:
                        actual_outcome = "X"
                    else:
                        actual_outcome = "2"

                    predicted_outcome = max(
                        ("1", "X", "2"),
                        key=lambda label: probabilities[label],
                    )

                    if predicted_outcome == actual_outcome:
                        bucket["correct_1x2"] += 1

                    bucket["brier_scores"].append(
                        _brier_score(probabilities, actual_outcome)
                    )

                    bucket["tested"] += 1

    final_markets = {}

    for key, bucket in results.items():
        tested = bucket["tested"]

        def average(values):
            return (
                round(sum(values) / len(values), 4)
                if values else None
            )

        final_markets[key] = {
            "metric": bucket["metric"],
            "period": bucket["period"],
            "tested": tested,
            "skipped": bucket["skipped"],
            "home_mae": average(bucket["home_absolute_errors"]),
            "away_mae": average(bucket["away_absolute_errors"]),
            "total_mae": average(bucket["total_absolute_errors"]),
            "1x2_accuracy": (
                round(bucket["correct_1x2"] / tested * 100, 2)
                if tested else None
            ),
            "1x2_brier": average(bucket["brier_scores"]),
        }

    total_tested = sum(
        item["tested"] for item in final_markets.values()
    )

    return {
        "success": True,
        "message": (
            "Walk-forward backtest completed."
            if total_tested
            else "No matches had enough earlier data for testing."
        ),
        "matches_loaded": len(records),
        "candidate_matches": sum(
            1 for record in records
            if record["date"] in date_set
        ),
        "predictions_tested": total_tested,
        "markets": final_markets,
    }
