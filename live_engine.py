
"""Live match engine for Corners & Cards Edge.

- Automatically refreshes live matches every 60 seconds.
- Refreshes the selected match's statistics.
- Saves timestamped snapshots.
- Supports multiple common GOAL API response structures.
- Uses verified values only; missing statistics are never zero.
- Keeps the existing pre-match statistical engine unchanged.
"""

import re
from datetime import datetime, timezone

import streamlit as st

from api_client import client_from_streamlit_secrets
from data_manager import save_live_snapshot
from data_processor import (
    extract_statistics,
    extract_yellow_cards_from_events,
    to_number,
)
from statistical_engine import analyze_fixture, market_probabilities


# ---------------------------------------------------------
# RESPONSE NORMALIZATION
# ---------------------------------------------------------

def _first(data, *keys):
    if not isinstance(data, dict):
        return None

    for key in keys:
        value = data.get(key)
        if value is not None and value != "":
            return value

    return None


def _unwrap_list(payload, keys):
    if isinstance(payload, list):
        return payload

    if not isinstance(payload, dict):
        return []

    for key in keys:
        value = payload.get(key)
        if isinstance(value, list):
            return value

    data = payload.get("data")

    if isinstance(data, list):
        return data

    if isinstance(data, dict):
        for key in keys:
            value = data.get(key)
            if isinstance(value, list):
                return value

    return []


def _fixture_list(payload):
    return _unwrap_list(
        payload,
        ("fixtures", "matches", "results", "items"),
    )


def _team_name(value):
    if isinstance(value, dict):
        return str(
            _first(value, "name", "teamName", "shortName", "title")
            or "Unknown"
        )
    return str(value or "Unknown")


def _normalize_fixture(raw):
    if not isinstance(raw, dict):
        return None

    fixture_id = _first(raw, "id", "fixtureId", "matchId")
    if fixture_id is None:
        return None

    home = _first(raw, "homeTeam", "homeTeamName", "home")
    away = _first(raw, "awayTeam", "awayTeamName", "away")

    return {
        "id": str(fixture_id),
        "home": _team_name(home),
        "away": _team_name(away),
        "league": _team_name(
            _first(raw, "leagueName", "league", "competition")
        ),
        "raw": raw,
    }


def _minute(value):
    if value is None:
        return None

    if isinstance(value, (int, float)):
        return max(0, int(value))

    match = re.search(r"\d+", str(value))
    return int(match.group()) if match else None


def _clock(raw):
    status = str(
        _first(
            raw,
            "matchPeriod",
            "period",
            "matchStatus",
            "status",
        ) or ""
    ).strip().upper()

    raw_minute = _first(
        raw,
        "matchElapsed",
        "matchMinute",
        "minute",
    )
    minute = _minute(raw_minute)

    if any(x in status for x in ("HALF_TIME", "HALFTIME", "BREAK")):
        return 45, "halftime"

    if any(
        x in status
        for x in ("FINISHED", "FULL_TIME", "FULLTIME", "AFTER_EXTRA_TIME")
    ):
        return minute, "finished"

    if any(x in status for x in ("SECOND_HALF", "SECOND HALF", "2ND_HALF", "2H")):
        if minute is not None and minute <= 45:
            minute += 45
        return minute, "second_half"

    if any(x in status for x in ("FIRST_HALF", "FIRST HALF", "1ST_HALF", "1H")):
        return minute, "first_half"

    if minute is None:
        return None, "unknown"

    if minute <= 45:
        return minute, "first_half"

    if minute <= 90:
        return minute, "second_half"

    return minute, "finished"


# ---------------------------------------------------------
# STATISTICS
# ---------------------------------------------------------

def _recursive_stat_records(payload, period):
    """Use the existing normalizer first, then inspect nested formats."""
    records = extract_statistics(payload, period=period)

    if records:
        return records

    candidates = []

    def walk(node):
        if isinstance(node, list):
            for item in node:
                if isinstance(item, dict):
                    candidates.append(item)
                    walk(item)
        elif isinstance(node, dict):
            for value in node.values():
                if isinstance(value, (dict, list)):
                    walk(value)

    walk(payload)

    output = []

    for item in candidates:
        name = str(
            _first(item, "type", "name", "statistic", "label") or ""
        ).lower().replace("-", " ").replace("_", " ")

        if "corner" in name:
            metric = "corners"
        elif "yellow card" in name or "yellowcard" in name:
            metric = "yellow_cards"
        else:
            continue

        home = to_number(
            _first(item, "home", "homeValue", "home_value")
        )
        away = to_number(
            _first(item, "away", "awayValue", "away_value")
        )

        if home is not None and away is not None:
            output.append({
                "name": metric,
                "home": home,
                "away": away,
            })

    return output


def _metric_map(records):
    result = {}

    for item in records:
        name = item.get("name")
        home = to_number(item.get("home"))
        away = to_number(item.get("away"))

        if name not in ("corners", "yellow_cards"):
            continue

        if home is None or away is None:
            continue

        result[name] = {
            "home": home,
            "away": away,
            "total": home + away,
        }

    return result


def _event_side(event):
    side = str(
        _first(event, "side", "teamSide", "team", "participantType")
        or ""
    ).lower()

    if side in ("home", "h", "local", "home_team"):
        return "home"

    if side in ("away", "a", "visitor", "away_team"):
        return "away"

    team = event.get("team")

    if isinstance(team, dict):
        side = str(
            _first(team, "side", "type", "name") or ""
        ).lower()

        if "home" in side:
            return "home"
        if "away" in side:
            return "away"

    return None


def _event_minute(event):
    value = _first(event, "minute", "timeNum", "time", "elapsed")
    return _minute(value)


def _count_event_cards(events, period):
    """Count explicitly identified yellow-card events."""
    if isinstance(events, dict):
        events = events.get(
            "data",
            events.get("events", events.get("cards", [])),
        )

    if not isinstance(events, list):
        return None

    cards = []

    for event in events:
        if not isinstance(event, dict):
            continue

        card_text = " ".join(
            str(event.get(key) or "")
            for key in ("type", "detail", "card", "cardType", "description")
        ).lower()

        if "yellow" not in card_text:
            continue

        if "red" in card_text and "yellow" not in card_text:
            continue

        side = _event_side(event)
        minute = _event_minute(event)

        if side is None:
            continue

        cards.append((side, minute))

    if not cards:
        return None

    if period == "first_half" and any(
        minute is None for _, minute in cards
    ):
        return None

    home = 0
    away = 0

    for side, minute in cards:
        if period == "first_half" and not 1 <= minute <= 45:
            continue

        if side == "home":
            home += 1
        else:
            away += 1

    return {
        "home": home,
        "away": away,
        "total": home + away,
    }


def _get_cards(payload, events_payload, period):
    # Prefer the cards endpoint. Use events as a fallback.
    for source in (payload, events_payload):
        result = _count_event_cards(source, period)
        if result is not None:
            return result

    # Try the project's existing event normalizer.
    extracted = extract_yellow_cards_from_events(events_payload)

    if extracted:
        home = sum(
            1 for x in extracted
            if x.get("team") == "home"
            and (
                period == "full"
                or (
                    x.get("minute") is not None
                    and 1 <= x["minute"] <= 45
                )
            )
        )
        away = sum(
            1 for x in extracted
            if x.get("team") == "away"
            and (
                period == "full"
                or (
                    x.get("minute") is not None
                    and 1 <= x["minute"] <= 45
                )
            )
        )

        return {
            "home": home,
            "away": away,
            "total": home + away,
        }

    return None


# ---------------------------------------------------------
# LIVE DATA FETCH
# ---------------------------------------------------------

def fetch_live_data(fixture):
    api = client_from_streamlit_secrets()
    api.set_request_budget(4)

    fixture_id = fixture["id"]

    live_payload = api.get_live_fixtures()
    live_items = _fixture_list(live_payload)

    latest_raw = next(
        (
            item for item in live_items
            if str(_first(item, "id", "fixtureId", "matchId"))
            == fixture_id
        ),
        fixture["raw"],
    )

    full_payload = api.get_fixture_statistics(
        fixture_id,
        half="full",
    )

    first_payload = api.get_fixture_statistics(
        fixture_id,
        half="1half",
    )

    cards_payload = api.get_fixture_cards(fixture_id)

    try:
        events_payload = api.get_fixture_events(fixture_id)
    except Exception:
        events_payload = {}

    full_map = _metric_map(
        _recursive_stat_records(full_payload, "full")
    )

    first_map = _metric_map(
        _recursive_stat_records(first_payload, "first_half")
    )

    if "yellow_cards" not in full_map:
        value = _get_cards(cards_payload, events_payload, "full")
        if value is not None:
            full_map["yellow_cards"] = value

    if "yellow_cards" not in first_map:
        value = _get_cards(cards_payload, events_payload, "first_half")
        if value is not None:
            first_map["yellow_cards"] = value

    minute, phase = _clock(latest_raw)

    snapshot = {
        "fixture": latest_raw,
        "statistics": {
            "full": full_map,
            "first_half": first_map,
        },
        "captured_at": datetime.now(timezone.utc).isoformat(),
    }

    save_live_snapshot(
        fixture_id=fixture_id,
        raw_data=snapshot,
        match_minute=minute,
        match_period=phase,
    )

    return {
        "raw": latest_raw,
        "minute": minute,
        "phase": phase,
        "full": full_map,
        "first_half": first_map,
        "request_usage": api.get_request_usage(),
    }


# ---------------------------------------------------------
# LIVE PROBABILITIES
# ---------------------------------------------------------

def _live_probability(current, historical, minute, period, line):
    if current is None or minute is None:
        return None

    if historical.get("status") != "calculated":
        return None

    expected = historical.get("expected")
    if expected is None:
        return None

    if period == "full":
        duration = 90.0
        elapsed = min(90.0, max(0.0, float(minute)))
    else:
        duration = 45.0
        elapsed = min(45.0, max(0.0, float(minute)))

    # Avoid dividing by zero and never subtract events already recorded.
    remaining_fraction = max(0.0, (duration - elapsed) / duration)
    expected_remaining = float(expected) * remaining_fraction
    expected_final = float(current) + expected_remaining

    probabilities = market_probabilities(
        expected=expected_final,
        alpha=float(historical.get("alpha") or 0.0),
        line=float(line),
    )

    return {
        "current": float(current),
        "remaining": expected_remaining,
        "final": expected_final,
        "over": probabilities["over"],
        "under": probabilities["under"],
        "distribution": probabilities.get("distribution", "unknown"),
    }


def _render_market(metric, period, current, historical, minute):
    title = (
        "Corners" if metric == "corners" else "Yellow cards"
    )
    title += " · " + (
        "Full match" if period == "full" else "First half"
    )

    st.markdown(f"**{title}**")

    if current is None:
        st.warning(
            "The API has not supplied verified current statistics "
            "for this market. No probability is shown."
        )
        return

    if historical.get("status") != "calculated":
        st.warning(
            "Historical evidence is insufficient for this market. "
            "No live probability is shown."
        )
        return

    default_line = (
        8.5 if metric == "corners"
        else 3.5 if period == "full"
        else 1.5
    )

    line = st.number_input(
        f"{title} line",
        min_value=0.5,
        max_value=30.5,
        value=default_line,
        step=0.5,
        key=f"live_line_{metric}_{period}",
    )

    result = _live_probability(
        current=current,
        historical=historical,
        minute=minute,
        period=period,
        line=line,
    )

    if result is None:
        st.warning("Unable to calculate this market.")
        return

    cols = st.columns(4)
    cols[0].metric("Current", f"{result['current']:.0f}")
    cols[1].metric("Expected remaining", f"{result['remaining']:.2f}")
    cols[2].metric("Over", f"{result['over'] * 100:.1f}%")
    cols[3].metric("Under", f"{result['under'] * 100:.1f}%")

    st.caption(
        f"Estimated final count: {result['final']:.2f} · "
        f"Distribution: {result['distribution']}"
    )


# ---------------------------------------------------------
# STREAMLIT LIVE SECTION
# ---------------------------------------------------------

@st.fragment(run_every="60s")
def render_live_section():
    st.header("Live matches")
    st.caption(
        "Automatically refreshed every 60 seconds. "
        "Statistics and probabilities update for the selected match."
    )

    if "live_engine_fixtures" not in st.session_state:
        st.session_state.live_engine_fixtures = []

    if "live_engine_data" not in st.session_state:
        st.session_state.live_engine_data = {}

    if "live_engine_error" not in st.session_state:
        st.session_state.live_engine_error = None

    try:
        api = client_from_streamlit_secrets()
        api.set_request_budget(1)
        payload = api.get_live_fixtures()

        normalized = []
        seen = set()

        for raw in _fixture_list(payload):
            fixture = _normalize_fixture(raw)
            if fixture and fixture["id"] not in seen:
                normalized.append(fixture)
                seen.add(fixture["id"])

        st.session_state.live_engine_fixtures = normalized
        st.session_state.live_engine_error = None

    except Exception as error:
        st.session_state.live_engine_error = str(error)

    if st.session_state.live_engine_error:
        st.error(
            "Live fixture refresh failed: "
            + st.session_state.live_engine_error
        )

    fixtures = st.session_state.live_engine_fixtures

    if not fixtures:
        st.info("No live fixtures were returned by the API.")
        return

    options = {
        item["id"]: (
            f"{item['league']} · {item['home']} vs {item['away']}"
        )
        for item in fixtures
    }

    selected_id = st.selectbox(
        "Select live match",
        options=list(options.keys()),
        format_func=lambda value: options[value],
        key="live_engine_selected",
    )

    fixture = next(x for x in fixtures if x["id"] == selected_id)
    raw = fixture["raw"]

    data = st.session_state.live_engine_data.get(selected_id)

    if st.button(
        "Update selected match now",
        type="primary",
        use_container_width=True,
        key=f"live_engine_update_{selected_id}",
    ):
        data = None

    # Fetch automatically on first selection and when the user requests it.
    if data is None:
        try:
            with st.spinner("Updating match statistics..."):
                data = fetch_live_data(fixture)

            st.session_state.live_engine_data[selected_id] = data

        except Exception as error:
            st.error("Could not update selected match: " + str(error))
            return

    # Refresh the score and clock from the latest fixture payload.
    latest = data.get("raw", raw)
    minute = data.get("minute")
    phase = data.get("phase")

    home_score = _first(
        latest, "homeTeamScore", "homeScore", "home_score"
    )
    away_score = _first(
        latest, "awayTeamScore", "awayScore", "away_score"
    )

    score_cols = st.columns([2, 1, 2])

    with score_cols[0]:
        st.caption("HOME")
        st.subheader(fixture["home"])

    with score_cols[1]:
        st.caption(
            f"{minute}'" if minute is not None else phase.upper()
        )
        st.title(
            f"{home_score if home_score is not None else '—'}-"
            f"{away_score if away_score is not None else '—'}"
        )

    with score_cols[2]:
        st.caption("AWAY")
        st.subheader(fixture["away"])

    st.caption(
        f"Competition: {fixture['league']} · "
        f"Phase: {phase} · "
        f"Last update: {data.get('captured_at', 'unknown')}"
    )

    rows = []

    for period, label in (
        ("full", "Full match so far"),
        ("first_half", "First half"),
    ):
        for metric, metric_label in (
            ("corners", "Corners"),
            ("yellow_cards", "Yellow cards"),
        ):
            item = data[period].get(metric)
            rows.append({
                "Period": label,
                "Statistic": metric_label,
                "Home": item["home"] if item else "Unavailable",
                "Away": item["away"] if item else "Unavailable",
                "Total": item["total"] if item else "Unavailable",
            })

    st.subheader("Current statistics")
    st.dataframe(rows, use_container_width=True, hide_index=True)

    if phase == "finished":
        st.info(
            "The match is finished. Regular-time live probabilities "
            "are no longer displayed."
        )
        return

    if minute is None:
        st.warning(
            "The API did not provide a valid match clock. "
            "Live probabilities are disabled."
        )
        return

    kickoff = _first(
        latest,
        "kickoffUtc",
        "matchDate",
        "date",
        "fixtureDate",
    )

    cutoff = str(kickoff or "")[:10]

    if len(cutoff) != 10:
        st.warning("No valid fixture date. Historical analysis is disabled.")
        return

    try:
        historical = analyze_fixture(
            home_team=fixture["home"],
            away_team=fixture["away"],
            kickoff_date=cutoff,
        )
    except Exception as error:
        st.error("Historical analysis failed: " + str(error))
        return

    predictions = historical.get("predictions", {})

    st.subheader("Live Over / Under estimates")
    st.caption(
        "Experimental estimates using the pre-match expected count "
        "adjusted for remaining match time. These are not independently "
        "validated live betting probabilities."
    )

    for metric in ("corners", "yellow_cards"):
        item = data["full"].get(metric)
        historical_item = predictions.get(f"{metric}_full_total", {})

        _render_market(
            metric,
            "full",
            item["total"] if item else None,
            historical_item,
            minute,
        )

    if phase == "first_half":
        st.markdown("### First-half markets")

        for metric in ("corners", "yellow_cards"):
            item = data["first_half"].get(metric)

            # During the first half, full-match-so-far counts
            # are also first-half-so-far counts.
            if item is None:
                item = data["full"].get(metric)

            historical_item = predictions.get(
                f"{metric}_first_half_total",
                {},
            )

            _render_market(
                metric,
                "first_half",
                item["total"] if item else None,
                historical_item,
                minute,
            )
    else:
        st.info("First-half markets are hidden after halftime.")
