"""1X2 and Double Chance probabilities for corners and yellow cards."""

import math


def count_distribution(mean, alpha=0.0, maximum=100):
    """Return probabilities for integer counts from 0 to maximum."""
    mean = max(0.0, float(mean or 0.0))
    alpha = max(0.0, float(alpha or 0.0))

    if alpha > 1e-9:
        size = 1.0 / alpha
        p = size / (size + mean)
        q = 1.0 - p

        probability = p ** size
        values = [probability]

        for n in range(1, maximum + 1):
            probability *= ((n - 1 + size) / n) * q
            values.append(probability)
    else:
        probability = math.exp(-mean)
        values = [probability]

        for n in range(1, maximum + 1):
            probability *= mean / n
            values.append(probability)

    total = sum(values)

    if total <= 0:
        return [1.0] + [0.0] * maximum

    # Normalize the truncated distribution.
    return [value / total for value in values]


def outcome_probabilities(home_mean, away_mean, alpha=0.0):
    """Calculate 1, X, 2 and double-chance probabilities."""
    home_dist = count_distribution(home_mean, alpha)
    away_dist = count_distribution(away_mean, alpha)

    home_win = 0.0
    draw = 0.0
    away_win = 0.0

    for home_count, home_probability in enumerate(home_dist):
        for away_count, away_probability in enumerate(away_dist):
            probability = home_probability * away_probability

            if home_count > away_count:
                home_win += probability
            elif home_count == away_count:
                draw += probability
            else:
                away_win += probability

    total = home_win + draw + away_win

    if total > 0:
        home_win /= total
        draw /= total
        away_win /= total

    return {
        "1": home_win,
        "X": draw,
        "2": away_win,
        "1X": home_win + draw,
        "X2": draw + away_win,
        "12": home_win + away_win,
    }


def live_outcome_probabilities(
    current_home,
    current_away,
    expected_home,
    expected_away,
    minute,
    period="full",
    alpha=0.0,
):
    """Estimate final outcome using current counts and remaining means."""
    if any(
        value is None
        for value in (
            current_home,
            current_away,
            expected_home,
            expected_away,
            minute,
        )
    ):
        return None

    duration = 90.0 if period == "full" else 45.0
    elapsed = min(duration, max(0.0, float(minute)))
    remaining_fraction = max(0.0, (duration - elapsed) / duration)

    home_final = (
        float(current_home)
        + float(expected_home) * remaining_fraction
    )
    away_final = (
        float(current_away)
        + float(expected_away) * remaining_fraction
    )

    result = outcome_probabilities(
        home_final,
        away_final,
        alpha,
    )

    result["expected_home_final"] = home_final
    result["expected_away_final"] = away_final

    return result


def render_outcome_table(probabilities, st):
    """Display the six outcomes as percentages."""
    if not probabilities:
        st.warning("Insufficient data to calculate these outcomes.")
        return

    labels = ["1", "X", "2", "1X", "X2", "12"]

    columns = st.columns(3)

    for index, label in enumerate(labels):
        columns[index % 3].metric(
            label,
            f"{probabilities[label] * 100:.1f}%",
                    )