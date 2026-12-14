
import re
import streamlit as st
from datetime import date

from api_client import client_from_streamlit_secrets
from automatic_history import fetch_and_store_team_history
from data_manager import (
    get_database_summary,
    get_historical_matches,
    get_statistics_coverage,
)
from statistical_engine import analyze_fixture, market_probabilities
from data_processor import extract_statistics
from statistics_collector import StatisticsCollector
from live_engine import render_live_section


# =========================================================
# PAGE
# =========================================================

st.set_page_config(
    page_title="Corners & Cards Edge",
    page_icon="⚽",
    layout="wide",
)

st.title("⚽ Corners & Cards Edge")
st.caption(
    "Automatic historical-data collection and statistical "
    "analysis for football corners and yellow cards."
)


# =========================================================
# SESSION STATE
# =========================================================

DEFAULTS = {
    "fixtures": [],
    "fixtures_error": None,
    "fixtures_source": None,
    "selected_fixture": None,
    "analysis": None,
    "history_report": None,
    "analysis_error": None,
    "analysis_fixture_id": None,
    "live_fixtures": [],
    "live_error": None,
    "live_stats": None,
    "live_stats_error": None,
    "live_analysis": None,
    "live_analysis_fixture_id": None,
}

for key, value in DEFAULTS.items():
    if key not in st.session_state:
        st.session_state[key] = value


# =========================================================
# API CONNECTION
# =========================================================

api_ready = False

try:
    client_from_streamlit_secrets()
    api_ready = True
except Exception:
    api_ready = False


# =========================================================
# HELPERS
# =========================================================

def first_value(data, *keys):
    if not isinstance(data, dict):
        return None

    for key in keys:
        value = data.get(key)

        if value is not None and value != "":
            return value

    return None


def team_name(value):
    if isinstance(value, dict):
        return (
            first_value(
                value,
                "name",
                "teamName",
                "shortName",
                "title",
            )
            or "Unknown"
        )

    if value is None or value == "":
        return "Unknown"

    return str(value)


def normalize_fixture(item):
    if not isinstance(item, dict):
        return None

    home = first_value(
        item,
        "homeTeam",
        "homeTeamName",
        "home_team",
        "home",
    )

    away = first_value(
        item,
        "awayTeam",
        "awayTeamName",
        "away_team",
        "away",
    )

    fixture_id = first_value(
        item,
        "id",
        "fixtureId",
        "matchId",
    )

    kickoff = first_value(
        item,
        "kickoffUtc",
        "matchDate",
        "date",
        "fixtureDate",
    )

    league = first_value(
        item,
        "leagueName",
        "league",
        "competition",
    )

    status = first_value(
        item,
        "matchStatus",
        "status",
    )

    return {
        "fixture_id": str(fixture_id or ""),
        "home_team": team_name(home),
        "away_team": team_name(away),
        "kickoff": str(kickoff or "Unknown"),
        "league": team_name(league),
        "status": str(status or "Unknown"),
        "raw": item,
    }


def extract_fixture_list(payload):
    if isinstance(payload, list):
        return payload

    if not isinstance(payload, dict):
        raise ValueError("Unexpected fixture API response.")

    data = payload.get("data")

    if isinstance(data, list):
        return data

    if isinstance(data, dict):
        for key in ("fixtures", "items", "matches", "results"):
            if isinstance(data.get(key), list):
                return data[key]

    for key in ("fixtures", "items", "matches", "results"):
        if isinstance(payload.get(key), list):
            return payload[key]

    if data is None and payload.get("success") is True:
        return []

    raise ValueError(
        "Could not locate the fixture list in the API response."
    )


def fetch_all_date_fixtures(api_client, selected_date):
    endpoint = f"/fixtures/date/{selected_date.isoformat()}"

    page_size = 100
    max_pages = 20

    fixtures = []
    seen_ids = set()

    for page_number in range(max_pages):
        offset = page_number * page_size

        payload = api_client.get(
            endpoint,
            params={
                "limit": page_size,
                "offset": offset,
            },
        )

        page = extract_fixture_list(payload)

        if not page:
            break

        for item in page:
            if not isinstance(item, dict):
                continue

            fixture_id = first_value(
                item,
                "id",
                "fixtureId",
                "matchId",
            )

            if fixture_id is not None:
                fixture_id = str(fixture_id)

                if fixture_id in seen_ids:
                    continue

                seen_ids.add(fixture_id)

            fixtures.append(item)

        pagination = payload.get("pagination", {})

        if not isinstance(pagination, dict):
            pagination = {}

        has_more = pagination.get("hasMore")

        if has_more is False:
            break

        if has_more is None and len(page) < page_size:
            break

    return fixtures


def fixture_date(fixture):
    value = str(fixture.get("kickoff") or "").strip()

    if len(value) < 10:
        return None

    try:
        return date.fromisoformat(value[:10]).isoformat()
    except ValueError:
        return None


def fixture_label(fixture):
    return (
        f"{fixture['kickoff']} | "
        f"{fixture['home_team']} vs {fixture['away_team']}"
    )


def market_key(metric, period, side):
    return f"{metric}_{period}_{side}"


def display_market_name(metric, period, side):
    metric_name = (
        "Corners" if metric == "corners" else "Yellow cards"
    )

    period_name = (
        "Full match" if period == "full" else "First half"
    )

    side_name = {
        "total": "Total",
        "home": "Home team",
        "away": "Away team",
    }[side]

    return f"{period_name} · {side_name} · {metric_name}"


def show_expected(value):
    if value is None:
        return "Unavailable"

    return f"{float(value):.2f}"


# =========================================================
# LIVE MATCH HELPERS
# =========================================================

def get_live_minute(value):
    if value is None:
        return None

    match = re.search(r"\d+", str(value))

    if not match:
        return None

    return int(match.group())


def get_live_clock(raw):
    raw_minute = first_value(
        raw,
        "matchElapsed",
        "matchMinute",
        "minute",
    )

    minute = get_live_minute(raw_minute)

    status = str(
        first_value(
            raw,
            "matchPeriod",
            "period",
            "matchStatus",
            "status",
        ) or ""
    ).strip().upper()

    if any(
        marker in status
        for marker in ("HALF_TIME", "HALFTIME", "HT", "BREAK")
    ):
        return 45, "halftime", raw_minute

    if any(
        marker in status
        for marker in (
            "EXTRA_TIME",
            "EXTRATIME",
            "PENALTY",
            "FINISHED",
            "FULL_TIME",
            "FULLTIME",
            "FT",
        )
    ):
        return minute, "finished", raw_minute

    if any(
        marker in status
        for marker in (
            "SECOND_HALF",
            "SECOND HALF",
            "2ND_HALF",
            "2H",
        )
    ):
        if minute is not None and minute < 45:
            minute += 45

        return minute, "second_half", raw_minute

    if any(
        marker in status
        for marker in (
            "FIRST_HALF",
            "FIRST HALF",
            "1ST_HALF",
            "1H",
        )
    ):
        return minute, "first_half", raw_minute

    if minute is None:
        return None, "unknown", raw_minute

    if minute <= 45:
        return minute, "first_half", raw_minute

    if minute <= 90:
        return minute, "second_half", raw_minute

    return minute, "finished", raw_minute


def make_live_metric_map(records):
    mapped = {}

    for record in records:
        name = record.get("name")
        home = record.get("home")
        away = record.get("away")

        if (
            name in {"corners", "yellow_cards"}
            and home is not None
            and away is not None
        ):
            mapped[name] = {
                "home": float(home),
                "away": float(away),
                "total": float(home) + float(away),
            }

    return mapped


def get_verified_card_counts(cards_payload, period):
    """
    Empty card lists are not considered proof of zero cards.
    First-half counts also require known card minutes.
    """

    cards = StatisticsCollector._get_card_list(cards_payload)

    if not cards:
        return None

    return StatisticsCollector._count_cards(
        cards_payload,
        period,
    )


def calculate_live_market(
    current_count,
    historical_prediction,
    minute,
    period,
    line,
):
    if current_count is None:
        return None

    if minute is None:
        return None

    if historical_prediction.get("status") != "calculated":
        return None

    expected = historical_prediction.get("expected")

    if expected is None:
        return None

    if period == "full":
        remaining_fraction = max(
            0.0,
            (90.0 - minute) / 90.0,
        )
    else:
        remaining_fraction = max(
            0.0,
            (45.0 - minute) / 45.0,
        )

    expected_remaining = (
        float(expected) * remaining_fraction
    )

    expected_final = (
        float(current_count) + expected_remaining
    )

    probabilities = market_probabilities(
        expected=expected_final,
        alpha=float(
            historical_prediction.get("alpha") or 0.0
        ),
        line=line,
    )

    return {
        "current": float(current_count),
        "expected_remaining": expected_remaining,
        "expected_final": expected_final,
        "over": probabilities["over"],
        "under": probabilities["under"],
        "distribution": probabilities["distribution"],
        "line": line,
    }


def render_live_market(
    label,
    metric,
    period,
    current_count,
    historical_prediction,
    minute,
):
    st.markdown(f"**{label}**")

    if current_count is None:
        st.warning(
            "Current statistic unavailable. "
            "No probability calculated."
        )
        return

    if historical_prediction.get("status") != "calculated":
        st.warning(
            "Insufficient historical data for this market."
        )
        return

    default_line = (
        8.5 if metric == "corners"
        else 3.5 if period == "full"
        else 1.5
    )

    line = st.number_input(
        f"{label} line",
        min_value=0.5,
        max_value=30.5,
        value=default_line,
        step=0.5,
        key=f"live_line_{metric}_{period}",
    )

    result = calculate_live_market(
        current_count=current_count,
        historical_prediction=historical_prediction,
        minute=minute,
        period=period,
        line=line,
    )

    if result is None:
        st.warning("Unable to calculate this live market.")
        return

    columns = st.columns(4)

    columns[0].metric(
        "Current count",
        f"{result['current']:.0f}",
    )

    columns[1].metric(
        "Expected remaining",
        f"{result['expected_remaining']:.2f}",
    )

    columns[2].metric(
        "Over probability",
        f"{result['over'] * 100:.1f}%",
    )

    columns[3].metric(
        "Under probability",
        f"{result['under'] * 100:.1f}%",
    )

    st.caption(
        f"Line: {line} | "
        f"Estimated final count: {result['expected_final']:.2f} | "
        f"Distribution: {result['distribution']}"
    )


# =========================================================
# SIDEBAR
# =========================================================

with st.sidebar:
    st.header("Settings")

    selected_date = st.date_input(
        "Fixture date",
        value=date.today(),
    )

    matches_per_team = st.selectbox(
        "Recent matches per team",
        options=[5, 8, 10],
        index=2,
    )

    st.divider()
    st.subheader("GOAL API")

    if api_ready:
        st.success("API key configured")
    else:
        st.error("API key not configured")

    st.caption(
        "Automatic history collection has a maximum local "
        "request budget of 200 requests per analysis."
    )

    st.caption(
        "The app does not train a machine-learning model."
    )


# =========================================================
# DATABASE OVERVIEW
# =========================================================

try:
    database_summary = get_database_summary()
    coverage = get_statistics_coverage()

except Exception as error:
    database_summary = {}
    coverage = {}
    st.error(f"Database error: {error}")


overview = st.columns(3)

overview[0].metric(
    "Stored matches",
    database_summary.get("historical_matches", 0),
)

overview[1].metric(
    "Statistics records",
    database_summary.get("statistics_records", 0),
)

overview[2].metric(
    "Live snapshots",
    database_summary.get("live_snapshots", 0),
)

st.divider()


# =========================================================
# LIVE MATCHES AND LIVE PROBABILITIES
# =========================================================

st.header("Live matches")

st.caption(
    "Live scores, current corners/cards and experimental "
    "Over/Under estimates. Live statistics are kept separate "
    "from the pre-match historical model."
)


if st.button(
    "Refresh live matches",
    use_container_width=True,
    disabled=not api_ready,
    key="refresh_live_matches",
):
    st.session_state.live_error = None
    st.session_state.live_stats = None
    st.session_state.live_stats_error = None
    st.session_state.live_analysis = None
    st.session_state.live_analysis_fixture_id = None

    try:
        live_client = client_from_streamlit_secrets()
        live_client.set_request_budget(1)

        with st.spinner("Checking matches currently in play..."):
            payload = live_client.get_live_fixtures()
            raw_live = extract_fixture_list(payload)

        normalized = []
        seen = set()

        for raw_item in raw_live:
            item = normalize_fixture(raw_item)

            if (
                item
                and item["fixture_id"]
                and item["fixture_id"] not in seen
            ):
                item["raw"] = raw_item
                normalized.append(item)
                seen.add(item["fixture_id"])

        st.session_state.live_fixtures = normalized

    except Exception as error:
        st.session_state.live_error = str(error)


if st.session_state.live_error:
    st.error(
        "Could not retrieve live matches: "
        + st.session_state.live_error
    )


live_fixtures = st.session_state.live_fixtures


if live_fixtures:
    st.success(
        f"{len(live_fixtures)} live match(es) found."
    )

    live_ids = [
        item["fixture_id"]
        for item in live_fixtures
    ]

    def live_fixture_label(fixture_id):
        item = next(
            x for x in live_fixtures
            if x["fixture_id"] == fixture_id
        )

        raw = item["raw"]

        home_score = first_value(
            raw,
            "homeTeamScore",
            "homeScore",
            "home_score",
        )

        away_score = first_value(
            raw,
            "awayTeamScore",
            "awayScore",
            "away_score",
        )

        minute = first_value(
            raw,
            "matchElapsed",
            "matchMinute",
            "minute",
        )

        score = (
            f"{home_score if home_score is not None else '—'}-"
            f"{away_score if away_score is not None else '—'}"
        )

        clock = (
            f"{minute}'"
            if minute is not None
            else "clock unavailable"
        )

        return (
            f"{item['league']} | "
            f"{item['home_team']} {score} "
            f"{item['away_team']} | {clock}"
        )

    selected_live_id = st.selectbox(
        "Choose a live match",
        options=live_ids,
        format_func=live_fixture_label,
        key="live_fixture_selector",
    )

    live_fixture = next(
        item for item in live_fixtures
        if item["fixture_id"] == selected_live_id
    )

    raw = live_fixture["raw"]

    home_score = first_value(
        raw,
        "homeTeamScore",
        "homeScore",
        "home_score",
    )

    away_score = first_value(
        raw,
        "awayTeamScore",
        "awayScore",
        "away_score",
    )

    minute, phase, raw_minute = get_live_clock(raw)

    match_status = first_value(
        raw,
        "matchPeriod",
        "period",
        "matchStatus",
        "status",
    ) or "LIVE"

    score_cols = st.columns([2, 1, 2])

    with score_cols[0]:
        st.caption("HOME")
        st.subheader(live_fixture["home_team"])

    with score_cols[1]:
        st.caption(
            f"{raw_minute}'"
            if raw_minute is not None
            else str(match_status)
        )

        st.title(
            f"{home_score if home_score is not None else '—'}-"
            f"{away_score if away_score is not None else '—'}"
        )

    with score_cols[2]:
        st.caption("AWAY")
        st.subheader(live_fixture["away_team"])

    st.write(
        f"**Competition:** {live_fixture['league']}  |  "
        f"**Status:** {match_status}"
    )

    if st.button(
        "Load current corners, cards and probabilities",
        type="primary",
        use_container_width=True,
        key=f"load_live_stats_{selected_live_id}",
    ):
        st.session_state.live_stats = None
        st.session_state.live_stats_error = None
        st.session_state.live_analysis = None
        st.session_state.live_analysis_fixture_id = None

        try:
            live_client = client_from_streamlit_secrets()
            live_client.set_request_budget(3)

            with st.spinner("Loading current match statistics..."):
                full_payload = live_client.get_fixture_statistics(
                    selected_live_id,
                    half="full",
                )

                first_payload = live_client.get_fixture_statistics(
                    selected_live_id,
                    half="1half",
                )

                cards_payload = live_client.get_fixture_cards(
                    selected_live_id
                )

            full_values = extract_statistics(
                full_payload,
                period="full",
            )

            first_values = extract_statistics(
                first_payload,
                period="first_half",
            )

            full_map = make_live_metric_map(full_values)
            first_map = make_live_metric_map(first_values)

            # Use the cards endpoint only when it contains
            # an actual non-empty card list.
            if "yellow_cards" not in full_map:
                card_value = get_verified_card_counts(
                    cards_payload,
                    "full",
                )

                if card_value is not None:
                    full_map["yellow_cards"] = {
                        "home": card_value["home"],
                        "away": card_value["away"],
                        "total": (
                            card_value["home"]
                            + card_value["away"]
                        ),
                    }

            if "yellow_cards" not in first_map:
                card_value = get_verified_card_counts(
                    cards_payload,
                    "first_half",
                )

                if card_value is not None:
                    first_map["yellow_cards"] = {
                        "home": card_value["home"],
                        "away": card_value["away"],
                        "total": (
                            card_value["home"]
                            + card_value["away"]
                        ),
                    }

            st.session_state.live_stats = {
                "fixture_id": selected_live_id,
                "full": full_map,
                "first_half": first_map,
            }

            # Historical analysis uses the live fixture date,
            # not today's date, to exclude future matches.
            live_cutoff = fixture_date(live_fixture)

            if live_cutoff:
                with st.spinner(
                    "Calculating historical estimates..."
                ):
                    live_result = analyze_fixture(
                        home_team=live_fixture["home_team"],
                        away_team=live_fixture["away_team"],
                        kickoff_date=live_cutoff,
                    )

                st.session_state.live_analysis = live_result
                st.session_state.live_analysis_fixture_id = (
                    selected_live_id
                )

        except Exception as error:
            st.session_state.live_stats_error = str(error)


if st.session_state.live_stats_error:
    st.error(
        "Could not load live statistics or calculate estimates: "
        + st.session_state.live_stats_error
    )


current = st.session_state.live_stats


if current and current.get("fixture_id") == selected_live_id:
    st.subheader("Current match statistics")

    live_rows = []

    for period_name, label in (
        ("full", "Full match so far"),
        ("first_half", "First half"),
    ):
        values = current.get(period_name, {})

        for metric, metric_label in (
            ("corners", "Corners"),
            ("yellow_cards", "Yellow cards"),
        ):
            item = values.get(metric)

            live_rows.append({
                "Period": label,
                "Metric": metric_label,
                "Home": item["home"] if item else "Unavailable",
                "Away": item["away"] if item else "Unavailable",
                "Total": item["total"] if item else "Unavailable",
            })

    st.dataframe(
        live_rows,
        use_container_width=True,
        hide_index=True,
    )

    st.divider()
    st.subheader("Live Over / Under probabilities")

    live_analysis = st.session_state.live_analysis

    if minute is None:
        st.warning(
            "The API did not provide a usable match clock. "
            "Live probabilities are disabled."
        )

    elif phase == "finished":
        st.info(
            "This match is finished or in extra time. "
            "Regular-time live probabilities are not displayed."
        )

    elif not live_analysis:
        st.warning(
            "Historical analysis is unavailable. "
            "Check that the live fixture includes a valid kickoff date."
        )

    else:
        st.caption(
            "Experimental estimate: current event count plus "
            "historical expected events adjusted for remaining match time. "
            "This simple time-based approach is not yet independently "
            "validated or calibrated for live betting."
        )

        predictions = live_analysis.get("predictions", {})

        st.markdown("### Full-match markets")

        for metric, label in (
            ("corners", "Full-match corners"),
            ("yellow_cards", "Full-match yellow cards"),
        ):
            live_item = current["full"].get(metric)

            historical = predictions.get(
                f"{metric}_full_total",
                {},
            )

            render_live_market(
                label=label,
                metric=metric,
                period="full",
                current_count=(
                    live_item["total"]
                    if live_item is not None
                    else None
                ),
                historical_prediction=historical,
                minute=minute,
            )

        st.markdown("### First-half markets")

        if phase != "first_half":
            st.info(
                "The first half is already finished or has not started. "
                "First-half live probabilities are not displayed."
            )

        else:
            for metric, label in (
                ("corners", "First-half corners"),
                ("yellow_cards", "First-half yellow cards"),
            ):
                first_item = current["first_half"].get(metric)

                # During the first half, full-match-so-far counts
                # are also first-half-so-far counts.
                if first_item is None:
                    first_item = current["full"].get(metric)

                historical = predictions.get(
                    f"{metric}_first_half_total",
                    {},
                )

                render_live_market(
                    label=label,
                    metric=metric,
                    period="first_half",
                    current_count=(
                        first_item["total"]
                        if first_item is not None
                        else None
                    ),
                    historical_prediction=historical,
                    minute=minute,
                )

    st.caption(
        "Unavailable statistics are never treated as zero. "
        "Refresh the live matches and reload statistics to update "
        "the live estimates."
    )


elif not live_fixtures:
    st.info(
        "Press 'Refresh live matches' to check for matches "
        "currently in play."
    )


st.divider()


# =========================================================
# FIXTURE RETRIEVAL
# =========================================================

st.header("1. Today's fixtures")

st.write(
    "Choose a date and retrieve the available fixtures "
    "from GOAL API."
)

if st.button(
    "Fetch fixtures",
    type="primary",
    use_container_width=True,
    disabled=not api_ready,
):
    st.session_state.fixtures = []
    st.session_state.fixtures_error = None
    st.session_state.selected_fixture = None
    st.session_state.analysis = None
    st.session_state.history_report = None
    st.session_state.analysis_error = None
    st.session_state.analysis_fixture_id = None

    try:
        api_client = client_from_streamlit_secrets()

        with st.spinner("Retrieving fixtures..."):
            raw_fixtures = fetch_all_date_fixtures(
                api_client,
                selected_date,
            )

        normalized = [
            normalize_fixture(item)
            for item in raw_fixtures
        ]

        normalized = [
            item for item in normalized
            if item is not None and item["fixture_id"]
        ]

        st.session_state.fixtures = normalized
        st.session_state.fixtures_source = (
            selected_date.isoformat()
        )

    except Exception as error:
        st.session_state.fixtures_error = str(error)


if st.session_state.fixtures_error:
    st.error(
        "Could not retrieve fixtures: "
        + st.session_state.fixtures_error
    )


fixtures = st.session_state.fixtures


if fixtures:
    st.success(
        f"{len(fixtures)} fixtures retrieved."
    )

    st.caption(
        f"Fixture date: {st.session_state.fixtures_source}"
    )

    fixture_rows = [
        {
            "Kickoff": item["kickoff"],
            "Home": item["home_team"],
            "Away": item["away_team"],
            "Competition": item["league"],
            "Status": item["status"],
        }
        for item in fixtures
    ]

    st.dataframe(
        fixture_rows,
        use_container_width=True,
        hide_index=True,
    )

    selected_id = st.selectbox(
        "Select a match",
        options=[
            item["fixture_id"]
            for item in fixtures
        ],
        format_func=lambda value: fixture_label(
            next(
                item for item in fixtures
                if item["fixture_id"] == value
            )
        ),
        key="selected_fixture_id",
    )

    selected_fixture = next(
        item for item in fixtures
        if item["fixture_id"] == selected_id
    )

    previous = st.session_state.selected_fixture

    if (
        previous is None
        or previous.get("fixture_id") != selected_id
    ):
        st.session_state.analysis = None
        st.session_state.history_report = None
        st.session_state.analysis_error = None
        st.session_state.analysis_fixture_id = None

    st.session_state.selected_fixture = selected_fixture

    st.subheader("Selected match")

    home_col, vs_col, away_col = st.columns([2, 1, 2])

    with home_col:
        st.caption("HOME")
        st.subheader(selected_fixture["home_team"])

    with vs_col:
        st.caption(" ")
        st.subheader("VS")

    with away_col:
        st.caption("AWAY")
        st.subheader(selected_fixture["away_team"])

    st.write(
        f"**Competition:** {selected_fixture['league']}  \n"
        f"**Kickoff:** {selected_fixture['kickoff']}  \n"
        f"**Status:** {selected_fixture['status']}"
    )

else:
    st.info("Fetch fixtures to select a match.")


# =========================================================
# AUTOMATIC HISTORY + ANALYSIS
# =========================================================

st.divider()
st.header("2. Collect history and analyze")

selected_fixture = st.session_state.selected_fixture


if selected_fixture is None:
    st.info("Fetch fixtures and select a match first.")

else:
    selected_kickoff_date = fixture_date(selected_fixture)

    st.write(
        f"**{selected_fixture['home_team']} "
        f"vs {selected_fixture['away_team']}**"
    )

    if selected_kickoff_date is None:
        st.error(
            "The selected fixture has no valid date. "
            "Analysis cannot safely exclude future matches."
        )

    else:
        st.caption(
            f"Historical cutoff date: {selected_kickoff_date}. "
            "Only matches before this date should be used."
        )

        st.write(
            "When you start, the app will attempt to retrieve "
            f"the last {matches_per_team} completed results for "
            "each team, collect available match statistics, "
            "save them, and calculate the predictions."
        )

        if st.button(
            "Collect data and analyze match",
            type="primary",
            use_container_width=True,
            disabled=not api_ready,
        ):
            st.session_state.analysis = None
            st.session_state.history_report = None
            st.session_state.analysis_error = None
            st.session_state.analysis_fixture_id = None

            try:
                api_client = client_from_streamlit_secrets()

                with st.spinner(
                    "Retrieving team history and match statistics. "
                    "Please wait..."
                ):
                    history_report = fetch_and_store_team_history(
                        api_client=api_client,
                        selected_fixture=selected_fixture,
                        target_date=selected_kickoff_date,
                        matches_per_team=matches_per_team,
                        request_budget=200,
                    )

                st.session_state.history_report = history_report

                with st.spinner(
                    "Calculating statistical predictions..."
                ):
                    result = analyze_fixture(
                        home_team=selected_fixture["home_team"],
                        away_team=selected_fixture["away_team"],
                        kickoff_date=selected_kickoff_date,
                    )

                st.session_state.analysis = result

                st.session_state.analysis_fixture_id = (
                    selected_fixture["fixture_id"]
                )

            except Exception as error:
                st.session_state.analysis_error = str(error)


# =========================================================
# HISTORY COLLECTION REPORT
# =========================================================

history_report = st.session_state.history_report

if (
    history_report
    and st.session_state.analysis_fixture_id
    == (selected_fixture or {}).get("fixture_id")
):
    st.subheader("Automatic history report")

    report_cols = st.columns(4)

    report_cols[0].metric(
        "Results received",
        history_report.get("results_received", 0),
    )

    report_cols[1].metric(
        "Matches saved",
        history_report.get("matches_saved", 0),
    )

    report_cols[2].metric(
        "Statistics attempted",
        history_report.get("statistics_attempted", 0),
    )

    report_cols[3].metric(
        "Matches with statistics",
        history_report.get("statistics_with_data", 0),
    )

    request_cols = st.columns(2)

    request_cols[0].metric(
        "API requests used",
        history_report.get("requests_used", 0),
    )

    request_cols[1].metric(
        "API requests remaining",
        history_report.get("requests_remaining", 0),
    )

    errors = history_report.get("errors", [])

    if errors:
        with st.expander(
            f"Collection warnings and errors ({len(errors)})"
        ):
            for message in errors:
                st.warning(message)

    else:
        st.success(
            "The history collection completed without reported errors."
        )


# =========================================================
# PRE-MATCH PREDICTIONS
# =========================================================

if st.session_state.analysis_error:
    st.error(
        "Analysis failed: "
        + st.session_state.analysis_error
    )


analysis = st.session_state.analysis


if (
    analysis
    and st.session_state.analysis_fixture_id
    == (selected_fixture or {}).get("fixture_id")
):
    st.divider()
    st.header("3. Statistical predictions")

    st.write(
        f"**{analysis['home_team']} vs "
        f"{analysis['away_team']}**"
    )

    st.metric(
        "Evidence level",
        analysis.get("reliability", "Unknown"),
    )

    st.caption(
        f"Completed historical matches in database: "
        f"{analysis.get('historical_matches_in_database', 0)}"
    )

    predictions = analysis.get("predictions", {})

    rows = []

    for metric in ("corners", "yellow_cards"):
        for period_value in ("full", "first_half"):
            for side in ("total", "home", "away"):
                key = market_key(
                    metric,
                    period_value,
                    side,
                )

                item = predictions.get(key, {})
                expected = item.get("expected")

                rows.append({
                    "Market": display_market_name(
                        metric,
                        period_value,
                        side,
                    ),
                    "Expected": show_expected(expected),
                    "Status": (
                        "Calculated"
                        if item.get("status") == "calculated"
                        else "Insufficient data"
                    ),
                    "Home sample": item.get("sample_home", 0),
                    "Away sample": item.get("sample_away", 0),
                })

    st.dataframe(
        rows,
        use_container_width=True,
        hide_index=True,
    )

    st.subheader("Over / Under probability")

    metric_choice = st.selectbox(
        "Market",
        ["Corners", "Yellow cards"],
        key="prob_metric",
    )

    period_choice = st.selectbox(
        "Period",
        ["Full match", "First half"],
        key="prob_period",
    )

    side_choice = st.selectbox(
        "Selection",
        ["Total", "Home team", "Away team"],
        key="prob_side",
    )

    metric_value = (
        "corners"
        if metric_choice == "Corners"
        else "yellow_cards"
    )

    period_value = (
        "full"
        if period_choice == "Full match"
        else "first_half"
    )

    side_value = {
        "Total": "total",
        "Home team": "home",
        "Away team": "away",
    }[side_choice]

    selected_key = market_key(
        metric_value,
        period_value,
        side_value,
    )

    selected_prediction = predictions.get(
        selected_key,
        {},
    )

    expected = selected_prediction.get("expected")

    if (
        selected_prediction.get("status") == "calculated"
        and expected is not None
    ):
        line = st.number_input(
            "Market line",
            min_value=0.5,
            max_value=30.5,
            value=(
                8.5 if metric_value == "corners"
                else 3.5
            ),
            step=0.5,
        )

        try:
            probabilities = market_probabilities(
                expected=float(expected),
                alpha=float(
                    selected_prediction.get("alpha", 0.0)
                ),
                line=line,
            )

            prob_cols = st.columns(3)

            prob_cols[0].metric(
                "Expected count",
                f"{float(expected):.2f}",
            )

            prob_cols[1].metric(
                "Over probability",
                f"{probabilities['over'] * 100:.1f}%",
            )

            prob_cols[2].metric(
                "Under probability",
                f"{probabilities['under'] * 100:.1f}%",
            )

            st.caption(
                f"Distribution used: "
                f"{probabilities['distribution']}. "
                "These are model estimates, not guaranteed outcomes."
            )

        except Exception as error:
            st.error(
                f"Probability calculation failed: {error}"
            )

    else:
        st.warning(
            "There is not enough historical data to calculate "
            "a probability for this selection. Missing statistics "
            "are not treated as zero."
        )

    warnings = analysis.get("warnings", [])

    if warnings:
        st.subheader("Data limitations")

        for warning in warnings:
            st.warning(warning)

    with st.expander("Detailed historical evidence"):
        evidence = analysis.get("evidence", {})

        if evidence:
            st.json(evidence)

        else:
            st.info(
                "The statistical engine did not find enough "
                "data to produce detailed evidence."
            )


# =========================================================
# DATABASE COVERAGE
# =========================================================

st.divider()
st.header("4. Database statistics coverage")

st.caption(
    "Coverage shows how many stored matches have usable values "
    "for each metric and period. A low percentage means predictions "
    "may be unavailable or based on a small sample."
)


if coverage:
    coverage_rows = []

    labels = {
        "corners_full": "Corners · Full match",
        "corners_first_half": "Corners · First half",
        "yellow_cards_full": "Yellow cards · Full match",
        "yellow_cards_first_half": "Yellow cards · First half",
    }

    for key, label in labels.items():
        item = coverage.get(key, {})

        coverage_rows.append({
            "Metric": label,
            "Available matches": item.get("available", 0),
            "Missing matches": item.get("missing", 0),
            "Total matches": item.get("total", 0),
            "Coverage": (
                f"{item.get('percentage', 0):.2f}%"
            ),
        })

    st.dataframe(
        coverage_rows,
        use_container_width=True,
        hide_index=True,
    )

else:
    st.info("No coverage information is available yet.")


# =========================================================
# RECENT STORED MATCHES
# =========================================================

with st.expander("Recently stored historical matches"):
    try:
        stored_matches = get_historical_matches(limit=30)

        if stored_matches:
            st.dataframe(
                [
                    {
                        "Date": item.get("match_date"),
                        "Home": item.get("home_team"),
                        "Away": item.get("away_team"),
                        "Competition": item.get("league"),
                        "Status": item.get("status"),
                    }
                    for item in stored_matches
                ],
                use_container_width=True,
                hide_index=True,
            )

        else:
            st.info("No historical matches are stored yet.")

    except Exception as error:
        st.error(
            f"Could not load historical matches: {error}"
        )


# =========================================================
# FOOTER
# =========================================================

st.divider()
st.caption(
    "Corners & Cards Edge · Statistical analysis only. "
    "Predictions depend on the availability and quality of "
    "historical GOAL API data."
)