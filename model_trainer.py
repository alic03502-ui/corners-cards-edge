
"""Train separate models for the 12 corners and yellow-card markets."""

from typing import Any, Dict, List, Optional

from sklearn.ensemble import RandomForestRegressor
from sklearn.impute import SimpleImputer
from sklearn.metrics import mean_absolute_error
from sklearn.pipeline import Pipeline

from dataset_builder import build_historical_dataset
from feature_builder import build_training_dataset


TARGETS = [
    f"{metric}_{period}_{side}"
    for metric in ("corners", "yellow_cards")
    for period in ("full", "first_half")
    for side in ("total", "home", "away")
]

FEATURES = []

for team in ("home", "away"):
    for metric in ("corners", "yellow_cards"):
        for period in ("full", "first_half"):
            prefix = f"{team}_{metric}_{period}"

            FEATURES.extend([
                f"{prefix}_for_avg5",
                f"{prefix}_against_avg5",
                f"{prefix}_for_count5",
                f"{prefix}_against_count5",
            ])

FEATURES.extend([
    "home_previous_matches",
    "away_previous_matches",
])


COMPLETED_STATUSES = {
    "finished",
    "complete",
    "completed",
    "ft",
    "full time",
    "full_time",
    "match finished",
    "ended",
    "after extra time",
    "aet",
    "penalties",
    "pen",
}


def _is_completed(match: Dict[str, Any]) -> bool:
    status = str(match.get("status") or "").strip().lower()
    return status in COMPLETED_STATUSES


def _valid_target(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None

    try:
        number = float(value)

        if number < 0:
            return None

        return number

    except (TypeError, ValueError):
        return None


def _build_model() -> Pipeline:
    return Pipeline([
        (
            "imputer",
            SimpleImputer(strategy="median"),
        ),
        (
            "model",
            RandomForestRegressor(
                n_estimators=200,
                min_samples_leaf=3,
                random_state=42,
                n_jobs=-1,
            ),
        ),
    ])


def _prepare_rows(
    rows: List[Dict[str, Any]],
    target: str,
):
    usable_rows = []

    for row in rows:
        target_value = _valid_target(row.get(target))

        if target_value is None:
            continue

        usable_rows.append({
            "features": {
                feature: row.get(feature)
                for feature in FEATURES
            },
            "target": target_value,
            "match_date": str(row.get("match_date") or ""),
        })

    usable_rows.sort(
        key=lambda item: item["match_date"]
    )

    return usable_rows


def train_models(
    matches: Optional[List[Dict[str, Any]]] = None,
    min_rows: int = 20,
) -> Dict[str, Any]:

    if min_rows < 10:
        raise ValueError("min_rows must be at least 10.")

    if matches is None:
        matches = build_historical_dataset()

    completed_matches = [
        match
        for match in matches
        if _is_completed(match)
    ]

    training_rows = build_training_dataset(
        completed_matches
    )

    models = {}
    reports = {}
    distribution_params = {}

    for target in TARGETS:

        usable_rows = _prepare_rows(
            training_rows,
            target,
        )

        row_count = len(usable_rows)

        required_rows = (
            19 if target.startswith("yellow_cards_first_half_")
            else min_rows
        )

        if row_count < required_rows:
            reports[target] = {
                "status": "insufficient_data",
                "training_rows": row_count,
                "required_rows": required_rows,
            }
            continue

        split_index = int(row_count * 0.8)

        if split_index < 1 or split_index >= row_count:
            reports[target] = {
                "status": "insufficient_data",
                "training_rows": row_count,
                "required_rows": required_rows,
            }
            continue

        train_rows = usable_rows[:split_index]
        test_rows = usable_rows[split_index:]

        X_train = [
            [
                row["features"][feature]
                for feature in FEATURES
            ]
            for row in train_rows
        ]

        y_train = [
            row["target"]
            for row in train_rows
        ]

        X_test = [
            [
                row["features"][feature]
                for feature in FEATURES
            ]
            for row in test_rows
        ]

        y_test = [
            row["target"]
            for row in test_rows
        ]

        # Estimate market-specific overdispersion from training data only.
        target_mean = sum(y_train) / len(y_train)

        if len(y_train) > 1 and target_mean > 0:

            target_variance = sum(
                (value - target_mean) ** 2
                for value in y_train
            ) / (len(y_train) - 1)

            alpha = max(
                0.0,
                (target_variance - target_mean)
                / (target_mean ** 2),
            )

        else:
            target_variance = target_mean
            alpha = 0.0

        distribution_params[target] = {
            "alpha": float(alpha),
            "training_mean": float(target_mean),
            "training_variance": float(target_variance),
            "training_rows": len(y_train),
        }

        model = _build_model()
        model.fit(X_train, y_train)

        predictions = model.predict(X_test)

        baseline_value = sorted(y_train)[len(y_train) // 2]

        baseline_predictions = [
            baseline_value
            for _ in y_test
        ]

        model_mae = mean_absolute_error(
            y_test,
            predictions,
        )

        baseline_mae = mean_absolute_error(
            y_test,
            baseline_predictions,
        )

        models[target] = model

        reports[target] = {
            "status": "trained",
            "training_rows": len(train_rows),
            "testing_rows": len(test_rows),
            "mae": round(float(model_mae), 4),
            "baseline_mae": round(float(baseline_mae), 4),
            "beats_baseline": bool(model_mae < baseline_mae),
        }

    return {
        "models": models,
        "reports": reports,
        "distribution_params": distribution_params,
        "completed_matches": len(completed_matches),
        "training_rows": len(training_rows),
        "feature_count": len(FEATURES),
        "target_count": len(TARGETS),
    }


def get_model_summary(
    training_result: Dict[str, Any],
) -> Dict[str, Any]:

    reports = training_result.get("reports", {})

    trained = sum(
        1
        for report in reports.values()
        if report.get("status") == "trained"
    )

    insufficient = sum(
        1
        for report in reports.values()
        if report.get("status") == "insufficient_data"
    )

    beating_baseline = sum(
        1
        for report in reports.values()
        if report.get("status") == "trained"
        and report.get("beats_baseline")
    )

    return {
        "completed_matches": training_result.get(
            "completed_matches", 0
        ),
        "training_rows": training_result.get(
            "training_rows", 0
        ),
        "features": training_result.get(
            "feature_count", 0
        ),
        "markets_trained": trained,
        "markets_without_enough_data": insufficient,
        "markets_beating_baseline": beating_baseline,
    }
