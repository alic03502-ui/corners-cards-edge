
"""Count-distribution probabilities and fair odds.

Uses the regression model's expected count and a market-specific
dispersion estimate learned from historical training targets.

These are preliminary model probabilities, not proof of calibration.
"""

import math


def _poisson_cdf(k, mean):
    if k < 0:
        return 0.0
    if mean <= 0:
        return 1.0

    probability = math.exp(-mean)
    total = probability

    for value in range(1, k + 1):
        probability *= mean / value
        total += probability

    return min(1.0, max(0.0, total))


def _negative_binomial_cdf(k, mean, alpha):
    if k < 0:
        return 0.0
    if mean <= 0:
        return 1.0

    size = 1.0 / alpha
    success_probability = size / (size + mean)
    failure_probability = 1.0 - success_probability

    probability = success_probability ** size
    total = probability

    for value in range(1, k + 1):
        probability *= (
            (value - 1 + size) / value
        ) * failure_probability
        total += probability

    return min(1.0, max(0.0, total))


def calculate_market_probabilities(
    expected_value: float,
    alpha: float,
    line: float,
):
    """Calculate over/under probabilities for an integer event count."""

    mean = max(0.0, float(expected_value))
    dispersion = max(0.0, float(alpha))
    market_line = float(line)

    # Over 8.5 means 9 or more; under 8.5 means 8 or fewer.
    cutoff = math.floor(market_line)

    if dispersion <= 1e-9:
        under_probability = _poisson_cdf(cutoff, mean)
        distribution = "Poisson"
    else:
        under_probability = _negative_binomial_cdf(
            cutoff, mean, dispersion
        )
        distribution = "Negative Binomial"

    under_probability = min(
        1.0, max(0.0, under_probability)
    )
    over_probability = 1.0 - under_probability

    return {
        "over_probability": over_probability,
        "under_probability": under_probability,
        "distribution": distribution,
        "alpha": dispersion,
        "line": market_line,
        "expected_value": mean,
    }
