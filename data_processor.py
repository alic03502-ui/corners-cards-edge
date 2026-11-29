
"""Data normalization and validation for Corners & Cards Edge.

Missing values remain None.
Unknown card types are not counted as yellow cards.
Unverified API response structures are not assumed.
"""

from typing import Any, Optional


PERIOD_ALIASES = {
    "full": "full",
    "full_time": "full",
    "fulltime": "full",
    "match": "full",
    "full_match": "full",
    "first_half": "first_half",
    "firsthalf": "first_half",
    "1st_half": "first_half",
    "1half": "first_half",
    "second_half": "second_half",
    "secondhalf": "second_half",
    "2nd_half": "second_half",
    "2half": "second_half",
}


def normalize_text(value: Any) -> str:
    if value is None:
        return ""

    return (
        str(value)
        .strip()
        .lower()
        .replace("-", "_")
        .replace(" ", "_")
    )


def to_number(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None

    if isinstance(value, str):
        value = value.strip()

        if not value:
            return None

    try:
        number = float(value)

        if number < 0:
            return None

        return number

    except (TypeError, ValueError):
        return None


def normalize_period(period: Any) -> Optional[str]:
    return PERIOD_ALIASES.get(normalize_text(period))


def normalize_team_side(side: Any) -> Optional[str]:
    key = normalize_text(side)

    if key in {"home", "h", "local", "home_team"}:
        return "home"

    if key in {"away", "a", "visitor", "away_team"}:
        return "away"

    return None


def normalize_metric_name(name: Any) -> Optional[str]:
    key = normalize_text(name)

    corner_names = {
        "corner",
        "corners",
        "corner_kicks",
        "corner_kick",
    }

    yellow_card_names = {
        "yellow_card",
        "yellow_cards",
        "yellowcard",
        "yellowcards",
    }

    if key in corner_names:
        return "corners"

    if key in yellow_card_names:
        return "yellow_cards"

    return None


def extract_statistics(
    payload: Any,
    period: str = "full",
) -> list[dict]:

    normalized_period = normalize_period(period)

    if normalized_period is None:
        return []

    candidates = []

    def collect(node: Any):
        if isinstance(node, list):
            candidates.extend(node)
            return

        if not isinstance(node, dict):
            return

        if isinstance(node.get("data"), list):
            candidates.extend(node["data"])

        data = node.get("data")

        if isinstance(data, dict):
            match = data.get("match")

            if isinstance(match, dict):
                period_keys = {
                    "full": ["fullTime", "full_time", "full"],
                    "first_half": [
                        "firstHalf",
                        "first_half",
                        "1half",
                    ],
                    "second_half": [
                        "secondHalf",
                        "second_half",
                        "2half",
                    ],
                }

                for key in period_keys[normalized_period]:
                    section = match.get(key)

                    if isinstance(section, list):
                        candidates.extend(section)

        match = node.get("match")

        if isinstance(match, dict):
            period_keys = {
                "full": ["fullTime", "full_time", "full"],
                "first_half": [
                    "firstHalf",
                    "first_half",
                    "1half",
                ],
                "second_half": [
                    "secondHalf",
                    "second_half",
                    "2half",
                ],
            }

            for key in period_keys[normalized_period]:
                section = match.get(key)

                if isinstance(section, list):
                    candidates.extend(section)

    collect(payload)

    results = []

    for item in candidates:
        if not isinstance(item, dict):
            continue

        name = (
            item.get("type")
            or item.get("name")
            or item.get("statistic")
        )

        metric = normalize_metric_name(name)

        if metric is None:
            continue

        home = to_number(
            item.get("home", item.get("homeValue"))
        )

        away = to_number(
            item.get("away", item.get("awayValue"))
        )

        results.append({
            "name": metric,
            "home": home,
            "away": away,
            "period": normalized_period,
            "raw": item,
        })

    return results


def extract_yellow_cards_from_events(
    events: Any,
) -> list[dict]:

    if isinstance(events, dict):
        events = events.get("data", events.get("events", []))

    if not isinstance(events, list):
        return []

    results = []

    for event in events:
        if not isinstance(event, dict):
            continue

        event_type = normalize_text(event.get("type"))

        detail = normalize_text(
            event.get("detail")
            or event.get("card")
            or event.get("cardType")
        )

        combined = f"{event_type}_{detail}"

        explicitly_yellow = (
            "yellow_card" in combined
            or "yellowcard" in combined
        )

        if not explicitly_yellow:
            continue

        side = normalize_team_side(
            event.get("side")
            or event.get("teamSide")
            or event.get("team")
        )

        if side is None:
            continue

        minute_value = event.get("minute")

        if minute_value is None:
            minute_value = event.get("time")

        results.append({
            "name": "yellow_cards",
            "team": side,
            "minute": to_number(minute_value),
            "raw": event,
        })

    return results


def count_yellow_cards(
    events: Any,
    period: str = "full",
) -> dict:
    """Count explicitly identified yellow cards.

    For first-half counts, a zero is returned only when at least
    one identifiable yellow-card event exists and every identified
    card has a known minute. This permits confirmed second-half-only
    card lists to produce a first-half zero.

    If there are no identifiable cards, or any identified card has
    an unknown minute, first-half values remain None.
    """

    normalized_period = normalize_period(period)

    missing = {
        "home": None,
        "away": None,
        "total": None,
    }

    if normalized_period is None:
        return missing

    cards = extract_yellow_cards_from_events(events)

    if not cards:
        return missing

    if normalized_period == "first_half":
        # Do not claim zero if any identified card has an
        # unknown minute: its period cannot be established.
        if any(card["minute"] is None for card in cards):
            return missing

    home_count = 0
    away_count = 0

    for card in cards:
        minute = card["minute"]

        if normalized_period == "first_half":
            if not 1 <= minute <= 45:
                continue

        if card["team"] == "home":
            home_count += 1

        elif card["team"] == "away":
            away_count += 1

    return {
        "home": home_count,
        "away": away_count,
        "total": home_count + away_count,
    }


def build_market_records(
    fixture_id: str,
    statistics: list[dict],
) -> list[dict]:

    if not fixture_id:
        return []

    records = []

    for stat in statistics:
        metric = stat.get("name")
        period = normalize_period(stat.get("period"))

        if metric not in {"corners", "yellow_cards"}:
            continue

        if period not in {"full", "first_half"}:
            continue

        home = to_number(stat.get("home"))
        away = to_number(stat.get("away"))

        total = None

        if home is not None and away is not None:
            total = home + away

        records.append({
            "fixture_id": str(fixture_id),
            "metric": metric,
            "period": period,
            "total": total,
            "home": home,
            "away": away,
        })

    return records


def validate_match_record(record: dict) -> tuple[bool, list[str]]:

    errors = []

    if not isinstance(record, dict):
        return False, ["Record must be a dictionary."]

    if not record.get("fixture_id"):
        errors.append("Missing fixture_id.")

    if record.get("metric") not in {
        "corners",
        "yellow_cards",
    }:
        errors.append("Unsupported metric.")

    if record.get("period") not in {
        "full",
        "first_half",
    }:
        errors.append("Unsupported period.")

    for field in ("total", "home", "away"):
        value = record.get(field)

        if value is not None and to_number(value) is None:
            errors.append(
                f"Invalid numeric value for {field}."
            )

    return len(errors) == 0, errors


def process_match_statistics(
    fixture_id: str,
    payload: Any,
    period: str = "full",
) -> list[dict]:

    extracted = extract_statistics(
        payload,
        period=period,
    )

    records = build_market_records(
        fixture_id,
        extracted,
    )

    valid_records = []

    for record in records:
        valid, _ = validate_match_record(record)

        if valid:
            valid_records.append(record)

    return valid_records

