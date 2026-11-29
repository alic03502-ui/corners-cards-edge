
"""Generate pre-match corners and yellow-card predictions."""

from typing import Any, Dict, List, Optional

from dataset_builder import build_historical_dataset
from feature_builder import (
    _build_team_history,
    _team_features,
)
from model_trainer import FEATURES, TARGETS, _is_completed


def build_fixture_features(
    home_team: str,
    away_team: str,
    kickoff_date: str,
    matches: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Build past-only features for an upcoming fixture."""

    if not home_team or not away_team:
        raise ValueError("Both team names are required.")

    if not kickoff_date:
        raise ValueError("kickoff_date is required.")

    if matches is None:
        matches = build_historical_dataset()

    completed_matches = [
        match
        for match in matches
        if _is_completed(match)
    ]

    team_history = _build_team_history(completed_matches)

    cutoff = str(kickoff_date)

    home_key = str(home_team).strip().lower()
    away_key = str(away_team).strip().lower()

    home_previous = [
        item
        for item in team_history.get(home_key, [])
        if item["date"] < cutoff
    ]

    away_previous = [
        item
        for item in team_history.get(away_key, [])
        if item["date"] < cutoff
    ]

    features = {}

    for name, value in _team_features(home_previous).items():
        features[f"home_{name}"] = value

    for name, value in _team_features(away_previous).items():
        features[f"away_{name}"] = value

    features["home_previous_matches"] = len(home_previous)
    features["away_previous_matches"] = len(away_previous)

    return features


def predict_fixture(
    training_result: Dict[str, Any],
    home_team: str,
    away_team: str,
    kickoff_date: str,
    matches: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Predict expected counts for all trained markets."""

    features = build_fixture_features(
        home_team=home_team,
        away_team=away_team,
        kickoff_date=kickoff_date,
        matches=matches,
    )

    models = training_result.get("models", {})
    predictions = {}

    feature_values = [
        features.get(feature)
        for feature in FEATURES
    ]

    for target in TARGETS:

        model = models.get(target)

        if model is None:
            predictions[target] = {
                "status": "model_not_available",
                "expected_value": None,
            }
            continue

        try:
            value = float(
                model.predict([feature_values])[0]
            )

            predictions[target] = {
                "status": "predicted",
                "expected_value": round(
                    max(0.0, value),
                    2,
                ),
            }

        except (TypeError, ValueError, RuntimeError):
            predictions[target] = {
                "status": "prediction_error",
                "expected_value": None,
            }

    return {
        "home_team": home_team,
        "away_team": away_team,
        "kickoff_date": kickoff_date,
        "home_previous_matches": features[
            "home_previous_matches"
        ],
        "away_previous_matches": features[
            "away_previous_matches"
        ],
        "predictions": predictions,
    }
