
import streamlit as st
from datetime import date

from api_client import client_from_streamlit_secrets
from data_manager import (
    get_database_summary,
    get_historical_matches,
)
from dataset_builder import get_dataset_summary
from historical_sync import (
    sync_todays_fixture_history,
    format_sync_report,
)
from statistical_engine import (
    analyze_fixture,
    market_probabilities,
)


# ==================================================
# PAGE CONFIGURATION
# ==================================================

st.set_page_config(
    page_title="Corners & Cards Edge",
    page_icon="⚽",
    layout="wide",
    initial_sidebar_state="expanded",
)

st.title("⚽ Corners & Cards Edge")
st.caption(
    "Historical statistical analysis for football corners "
    "and yellow-card markets"
)


# ==================================================
# SESSION STATE
# ==================================================

defaults = {
    "sync_report": None,
    "sync_error": None,
    "api_fixtures": [],
    "api_fixtures_error": None,
    "api_fixtures_source": None,
    "selected_api_fixture": None,
    "prediction_result": None,
    "prediction_error": None,
    "prediction_fixture_id": None,
    "diagnostic_results": None,
    "diagnostic_error": None,
}

for key, value in defaults.items():
    if key not in st.session_state:
        st.session_state[key] = value


# ==================================================
# API KEY CHECK
# ==================================================

api_key_configured = False

try:
    client_from_streamlit_secrets()
    api_key_configured = True
except Exception:
    pass


# ==================================================
# HELPERS
# ==================================================

def get_value(data, *keys):
    """Return the first available non-empty dictionary value."""

    if not isinstance(data, dict):
        return None

    for key in keys:
        value = data.get(key)

        if value is not None and value != "":
            return value

    return None


def get_team_name(value):
    """Handle either a team name or a nested team object."""

    if isinstance(value, dict):
        return (
            value.get("name")
            or value.get("teamName")
            or value.get("shortName")
            or "Unknown"
        )

    if value is None or value == "":
        return "Unknown"

    return str(value)


def normalize_fixture(fixture):
    """Convert API fixture fields into one consistent structure."""

    if not isinstance(fixture, dict):
        return None

    home = get_value(
        fixture,
        "homeTeam",
        "homeTeamName",
        "home_team",
        "home",
    )

    away = get_value(
        fixture,
        "awayTeam",
        "awayTeamName",
        "away_team",
        "away",
    )

    league = get_value(
        fixture,
        "leagueName",
        "league",
        "competition",
    )

    country = get_value(
        fixture,
        "countryName",
        "country",
    )

    kickoff = get_value(
        fixture,
        "kickoffUtc",
        "matchDate",
        "date",
        "fixtureDate",
    )

    fixture_id = get_value(
        fixture,
        "id",
        "fixtureId",
        "matchId",
    )

    score = fixture.get("score", {})

    if not isinstance(score, dict):
        score = {}

    home_score = get_value(
        fixture,
        "homeScore",
        "homeTeamScore",
    )

    away_score = get_value(
        fixture,
        "awayScore",
        "awayTeamScore",
    )

    if home_score is None:
        home_score = score.get("home")

    if away_score is None:
        away_score = score.get("away")

    return {
        "fixture_id": str(fixture_id or ""),
        "home_team": get_team_name(home),
        "away_team": get_team_name(away),
        "league": get_team_name(league),
        "country": get_team_name(country),
        "kickoff": str(kickoff or "Unknown"),
        "status": str(
            get_value(fixture, "matchStatus", "status") or "Unknown"
        ),
        "minute": get_value(
            fixture,
            "matchMinute",
            "matchElapsed",
            "minute",
        ),
        "home_score": home_score,
        "away_score": away_score,
        "raw": fixture,
    }


def extract_fixture_list(payload):
    """Extract fixtures from the API response."""

    if isinstance(payload, list):
        return payload

    if not isinstance(payload, dict):
        raise ValueError(
            "API response is not a JSON object or list."
        )

    data = payload.get("data")

    if isinstance(data, list):
        return data

    if isinstance(data, dict):
        for key in ("fixtures", "items", "matches", "results"):
            if isinstance(data.get(key), list):
                return data[key]

    if data is None and payload.get("success") is True:
        return []

    raise ValueError(
        "Could not find a fixture list in the API response. "
        "Inspect the raw response to verify its structure."
    )


def fetch_all_date_fixtures(api_client, selected_date):
    """
    Fetch all available fixtures for a date using pagination.

    Maximum: 20 pages of 100 fixtures.
    """

    endpoint = f"/fixtures/date/{selected_date.isoformat()}"

    page_size = 100
    max_pages = 20

    all_fixtures = []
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

        page_fixtures = extract_fixture_list(payload)

        if not page_fixtures:
            break

        for fixture in page_fixtures:

            if not isinstance(fixture, dict):
                continue

            fixture_id = get_value(
                fixture,
                "id",
                "fixtureId",
                "matchId",
            )

            if fixture_id is not None:
                fixture_id = str(fixture_id)

                if fixture_id in seen_ids:
                    continue

                seen_ids.add(fixture_id)

            all_fixtures.append(fixture)

        pagination = payload.get("pagination", {})

        if not isinstance(pagination, dict):
            pagination = {}

        has_more = pagination.get("hasMore")

        if has_more is False:
            break

        if has_more is None and len(page_fixtures) < page_size:
            break

    return all_fixtures


def market_label(target):
    """Convert a statistical engine target into a readable label."""

    if target.startswith("yellow_cards_"):
        metric = "Yellow cards"
        remaining = target[len("yellow_cards_"):]
    elif target.startswith("corners_"):
        metric = "Corners"
        remaining = target[len("corners_"):]
    else:
        return target

    period_part, side = remaining.rsplit("_", 1)

    period_name = {
        "full": "Full match",
        "first_half": "First half",
    }.get(period_part, period_part)

    side_name = {
        "total": "Total",
        "home": "Home team",
        "away": "Away team",
    }.get(side, side)

    return f"{period_name} {side_name} {metric}"


def fixture_label(fixture):
    return (
        f"{fixture['kickoff']} | "
        f"{fixture['home_team']} vs {fixture['away_team']}"
    )


def safe_date_from_kickoff(kickoff):
    """Extract a YYYY-MM-DD date from a fixture kickoff value."""

    if not kickoff or kickoff == "Unknown":
        return None

    value = str(kickoff).strip()

    if len(value) < 10:
        return None

    date_value = value[:10]

    try:
        date.fromisoformat(date_value)
        return date_value
    except ValueError:
        return None


def format_expected(value):
    if value is None:
        return "Unavailable"

    return round(float(value), 2)


# ==================================================
# LOAD STORED MATCHES
# ==================================================

try:
    stored_matches = get_historical_matches(limit=1000)
except Exception as error:
    stored_matches = []
    st.error(f"Could not load stored matches: {error}")


# ==================================================
# SIDEBAR
# ==================================================

with st.sidebar:

    st.header("Match filters")

    match_mode = st.radio(
        "Prediction mode",
        ["Pre-match", "Live"],
        horizontal=True,
    )

    market_family = st.selectbox(
        "Market",
        ["Corners", "Yellow cards"],
    )

    period = st.selectbox(
        "Match period",
        ["Full match", "First half"],
    )

    team_scope = st.selectbox(
        "Team scope",
        ["Total", "Home team", "Away team"],
    )

    st.divider()

    st.caption("GOAL API connection")

    if api_key_configured:
        st.success("API key configured")
    else:
        st.warning("API key missing")

    st.caption(
        "API requests are made only when you press a fetch, "
        "sync or diagnostic button."
    )


# ==================================================
# OVERVIEW
# ==================================================

col1, col2, col3 = st.columns(3)

col1.metric("Market", market_family)
col2.metric("Mode", match_mode)
col3.metric("Selection", f"{period} · {team_scope}")

st.divider()


# ==================================================
# MAIN TABS
# ==================================================

fixtures_tab, predictions_tab, data_tab = st.tabs(
    ["Fixtures", "Predictions", "Data & Statistics"]
)


# ==================================================
# FIXTURES TAB
# ==================================================

with fixtures_tab:

    st.subheader("GOAL API Fixtures")

    st.write(
        "Retrieve live matches or all available fixtures "
        "for a selected date."
    )

    if match_mode == "Live":

        st.info(
            "Live mode retrieves matches currently in play. "
            "The statistical engine still uses historical "
            "pre-match data; it does not yet adjust for live match state."
        )

        fetch_label = "Fetch Live Fixtures"
        selected_date = None

    else:

        selected_date = st.date_input(
            "Fixture date",
            value=date.today(),
            key="api_fixture_date",
        )

        fetch_label = "Fetch Fixtures for Selected Date"

    if st.button(
        fetch_label,
        type="primary",
        use_container_width=True,
        disabled=not api_key_configured,
    ):

        st.session_state.api_fixtures = []
        st.session_state.api_fixtures_error = None
        st.session_state.selected_api_fixture = None
        st.session_state.prediction_result = None
        st.session_state.prediction_error = None
        st.session_state.prediction_fixture_id = None

        try:

            with st.spinner("Connecting to GOAL API..."):

                api_client = client_from_streamlit_secrets()

                if match_mode == "Live":

                    payload = api_client.get_live_fixtures()
                    raw_fixtures = extract_fixture_list(payload)
                    source = "Live fixtures endpoint"

                else:

                    raw_fixtures = fetch_all_date_fixtures(
                        api_client,
                        selected_date,
                    )

                    source = (
                        "All available fixtures for "
                        f"{selected_date.isoformat()}"
                    )

                normalized = [
                    normalize_fixture(item)
                    for item in raw_fixtures
                ]

                normalized = [
                    item for item in normalized
                    if item is not None
                ]

                st.session_state.api_fixtures = normalized
                st.session_state.api_fixtures_source = source

        except Exception as error:

            st.session_state.api_fixtures_error = str(error)

    if st.session_state.api_fixtures_error:

        st.error(
            "Fixture retrieval failed: "
            + st.session_state.api_fixtures_error
        )

        st.info(
            "Check the API key, endpoint response and account access. "
            "Do not paste your API key into this chat."
        )

    fixtures = st.session_state.api_fixtures

    if fixtures:

        st.success(
            f"Retrieved {len(fixtures)} fixtures successfully."
        )

        st.caption(
            f"Source: {st.session_state.api_fixtures_source}"
        )

        table_rows = []

        for fixture in fixtures:

            score = "—"

            if (
                fixture["home_score"] is not None
                or fixture["away_score"] is not None
            ):
                score = (
                    f"{fixture['home_score'] if fixture['home_score'] is not None else 0}"
                    f" - "
                    f"{fixture['away_score'] if fixture['away_score'] is not None else 0}"
                )

            table_rows.append({
                "Kickoff": fixture["kickoff"],
                "Home": fixture["home_team"],
                "Score": score,
                "Away": fixture["away_team"],
                "Competition": fixture["league"],
                "Status": fixture["status"],
                "Minute": fixture["minute"] or "—",
            })

        st.dataframe(
            table_rows,
            use_container_width=True,
            hide_index=True,
        )

        valid_fixtures = [
            fixture for fixture in fixtures
            if fixture["fixture_id"]
        ]

        if valid_fixtures:

            fixture_ids = [
                fixture["fixture_id"]
                for fixture in valid_fixtures
            ]

            selected_id = st.selectbox(
                "Select a fixture",
                options=fixture_ids,
                format_func=lambda fixture_id: fixture_label(
                    next(
                        item for item in valid_fixtures
                        if item["fixture_id"] == fixture_id
                    )
                ),
                key="api_selected_fixture_id",
            )

            selected_fixture = next(
                item for item in valid_fixtures
                if item["fixture_id"] == selected_id
            )

            previous_id = None

            if st.session_state.selected_api_fixture:
                previous_id = (
                    st.session_state.selected_api_fixture.get("fixture_id")
                )

            st.session_state.selected_api_fixture = selected_fixture

            if previous_id != selected_id:
                st.session_state.prediction_result = None
                st.session_state.prediction_error = None
                st.session_state.prediction_fixture_id = None

            st.divider()
            st.subheader("Selected fixture")

            home_col, vs_col, away_col = st.columns([2, 1, 2])

            with home_col:
                st.markdown("**HOME**")
                st.subheader(selected_fixture["home_team"])

            with vs_col:
                st.markdown(" ")
                st.subheader("VS")

            with away_col:
                st.markdown("**AWAY**")
                st.subheader(selected_fixture["away_team"])

            info1, info2, info3 = st.columns(3)

            info1.metric(
                "Competition",
                selected_fixture["league"],
            )

            info2.metric(
                "Status",
                selected_fixture["status"],
            )

            info3.metric(
                "Kickoff",
                selected_fixture["kickoff"],
            )

            with st.expander("Raw fixture data"):
                st.json(selected_fixture["raw"])

        else:

            st.warning(
                "Fixtures were returned, but no fixture IDs were found. "
                "Inspect the raw API response."
            )

        with st.expander("API response summary"):
            st.write("Fixtures received:", len(fixtures))
            st.write("Endpoint:", st.session_state.api_fixtures_source)

    elif not st.session_state.api_fixtures_error:

        st.info(
            "No API fixtures loaded yet. Press the fetch button above."
        )

    if stored_matches:

        with st.expander("Previously imported historical matches"):

            st.caption(
                f"{len(stored_matches)} stored matches available "
                "in this database view."
            )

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


# ==================================================
# PREDICTIONS TAB — STATISTICAL ENGINE
# ==================================================

with predictions_tab:

    st.subheader("Statistical match analysis")

    st.caption(
        "No machine-learning training is required. "
        "Predictions are calculated from historical match statistics "
        "already stored in your database."
    )

    selected_fixture = st.session_state.selected_api_fixture

    if selected_fixture is None:

        st.warning(
            "First retrieve fixtures and select a match "
            "in the Fixtures tab."
        )

    else:

        home_team = selected_fixture["home_team"]
        away_team = selected_fixture["away_team"]
        fixture_id = selected_fixture["fixture_id"]

        st.write(f"**{home_team} vs {away_team}**")

        kickoff_date = safe_date_from_kickoff(
            selected_fixture.get("kickoff")
        )

        if kickoff_date is None:

            st.error(
                "The fixture date could not be read. "
                "The statistical engine needs a valid kickoff date "
                "to prevent using matches played after the fixture."
            )

        else:

            st.caption(
                f"Analysis date: {kickoff_date}. "
                "Only stored completed matches dated before this "
                "fixture are considered."
            )

            if match_mode == "Live":

                st.warning(
                    "Live mode currently displays historical "
                    "pre-match estimates. Current score, match minute "
                    "and live statistics are not yet incorporated."
                )

            if st.button(
                "Analyze Match",
                type="primary",
                use_container_width=True,
            ):

                st.session_state.prediction_error = None
                st.session_state.prediction_result = None
                st.session_state.prediction_fixture_id = None

                try:

                    with st.spinner(
                        "Analyzing historical team performance..."
                    ):

                        result = analyze_fixture(
                            home_team=home_team,
                            away_team=away_team,
                            kickoff_date=kickoff_date,
                        )

                        st.session_state.prediction_result = result
                        st.session_state.prediction_fixture_id = fixture_id

                except Exception as error:

                    st.session_state.prediction_error = str(error)

            if st.session_state.prediction_error:

                st.error(
                    "Analysis failed: "
                    + st.session_state.prediction_error
                )

            result = st.session_state.prediction_result

            if (
                result is not None
                and st.session_state.prediction_fixture_id == fixture_id
            ):

                st.divider()

                st.subheader("Analysis overview")

                col1, col2, col3 = st.columns(3)

                col1.metric(
                    "Historical matches in database",
                    result.get("historical_matches_in_database", 0),
                )

                col2.metric(
                    "Data reliability",
                    result.get("reliability", "Unknown"),
                )

                col3.metric(
                    "Analysis date",
                    result.get("kickoff_date", kickoff_date),
                )

                st.caption(
                    "Reliability is based on the available recent "
                    "corners samples. It is not a measure of proven "
                    "prediction accuracy."
                )

                # ------------------------------------------
                # EXPECTED COUNTS
                # ------------------------------------------

                st.divider()
                st.subheader("Expected match statistics")

                predictions = result.get("predictions", {})

                expected_rows = []

                market_order = [
                    "corners_full_total",
                    "corners_full_home",
                    "corners_full_away",
                    "corners_first_half_total",
                    "corners_first_half_home",
                    "corners_first_half_away",
                    "yellow_cards_full_total",
                    "yellow_cards_full_home",
                    "yellow_cards_full_away",
                    "yellow_cards_first_half_total",
                    "yellow_cards_first_half_home",
                    "yellow_cards_first_half_away",
                ]

                for target in market_order:

                    prediction = predictions.get(target, {})

                    expected_rows.append({
                        "Market": market_label(target),
                        "Expected count": format_expected(
                            prediction.get("expected")
                        ),
                        "Status": prediction.get(
                            "status",
                            "Unavailable",
                        ),
                        "Home sample": prediction.get(
                            "sample_home",
                            0,
                        ),
                        "Away sample": prediction.get(
                            "sample_away",
                            0,
                        ),
                    })

                st.dataframe(
                    expected_rows,
                    use_container_width=True,
                    hide_index=True,
                )

                # ------------------------------------------
                # OVER / UNDER PROBABILITIES
                # ------------------------------------------

                st.divider()

                st.subheader("Over / Under probabilities")

                st.write(
                    "Choose a line for each market. Probabilities "
                    "are calculated from the statistical distribution "
                    "estimated by the engine."
                )

                st.caption(
                    "For example, at 9.5 corners, Over means 10 or "
                    "more corners and Under means 9 or fewer. "
                    "These are estimates, not guaranteed outcomes."
                )

                probability_rows = []

                for target in market_order:

                    prediction = predictions.get(target, {})

                    expected = prediction.get("expected")
                    alpha = prediction.get("alpha", 0.0)

                    if (
                        prediction.get("status") != "calculated"
                        or expected is None
                    ):

                        probability_rows.append({
                            "Market": market_label(target),
                            "Expected": "Unavailable",
                            "Line": "—",
                            "Over": "Unavailable",
                            "Under": "Unavailable",
                            "Distribution": "—",
                        })

                        continue

                    default_line = max(
                        0.5,
                        float(int(float(expected))) + 0.5,
                    )

                    line = st.number_input(
                        f"{market_label(target)} — line",
                        min_value=0.5,
                        max_value=40.5,
                        value=float(default_line),
                        step=0.5,
                        key=f"stat_line_{fixture_id}_{target}",
                    )

                    calculated = market_probabilities(
                        expected=float(expected),
                        alpha=float(alpha),
                        line=float(line),
                    )

                    probability_rows.append({
                        "Market": market_label(target),
                        "Expected": round(float(expected), 2),
                        "Line": line,
                        "Over": f"{calculated['over']:.1%}",
                        "Under": f"{calculated['under']:.1%}",
                        "Distribution": calculated["distribution"],
                    })

                st.dataframe(
                    probability_rows,
                    use_container_width=True,
                    hide_index=True,
                )

                st.caption(
                    "The probability distribution is currently "
                    "estimated from historical totals. It still "
                    "requires out-of-sample calibration testing."
                )

                # ------------------------------------------
                # WARNINGS
                # ------------------------------------------

                warnings = result.get("warnings", [])

                if warnings:

                    st.divider()
                    st.subheader("Data warnings")

                    for warning in warnings:
                        st.warning(warning)

                # ------------------------------------------
                # FACTOR / EVIDENCE BREAKDOWN
                # ------------------------------------------

                st.divider()
                st.subheader("Historical evidence")

                evidence = result.get("evidence", {})

                if evidence:

                    for evidence_key, details in evidence.items():

                        readable_title = (
                            evidence_key
                            .replace("_", " ")
                            .title()
                        )

                        with st.expander(readable_title):

                            st.json(details)

                else:

                    st.info(
                        "No detailed historical evidence could be "
                        "calculated from the currently stored statistics."
                    )

                st.divider()

                st.info(
                    "Important: this version analyzes stored historical "
                    "statistics. It does not yet automatically retrieve "
                    "missing recent team matches or missing match statistics "
                    "when you press Analyze Match."
                )


# ==================================================
# DATA & STATISTICS TAB
# ==================================================

with data_tab:

    st.subheader("Database status")

    database_summary = get_database_summary()

    col1, col2, col3 = st.columns(3)

    col1.metric(
        "Historical matches",
        database_summary["historical_matches"],
    )

    col2.metric(
        "Statistics records",
        database_summary["statistics_records"],
    )

    col3.metric(
        "Live snapshots",
        database_summary["live_snapshots"],
    )

    st.divider()

    # ------------------------------------------
    # API STATUS
    # ------------------------------------------

    st.subheader("API connection")

    if api_key_configured:
        st.success("GOAL API key is configured.")
    else:
        st.warning("GOAL API key has not been configured.")

    st.caption(
        "A configured key does not guarantee that every endpoint, "
        "competition or statistics type is available."
    )

    st.divider()

    # ------------------------------------------
    # HISTORICAL SYNC
    # ------------------------------------------

    st.subheader("Today's Teams — Historical Statistics Sync")

    st.write(
        "Collect missing statistics from the previous completed "
        "matches of teams playing in the currently loaded fixtures."
    )

    st.info(
        "First fetch fixtures in the Fixtures tab. "
        "This sync uses matches already stored in your database "
        "to identify previous matches. It does not import a broad "
        "historical date range."
    )

    st.warning(
        "Current API safety limits: maximum 200 requests and "
        "60 inspected matches per run. Cached responses may be reused."
    )

    if st.button(
        "Sync Today's Teams' Previous 8 Matches",
        type="primary",
        use_container_width=True,
        disabled=not api_key_configured,
    ):

        st.session_state.sync_error = None
        st.session_state.sync_report = None

        try:

            with st.spinner(
                "Checking teams and collecting missing statistics..."
            ):

                api_client = client_from_streamlit_secrets()

                report = sync_todays_fixture_history(
                    api_client=api_client,
                    fixtures=st.session_state.api_fixtures,
                    matches_per_team=8,
                    max_inspect_fixtures=60,
                )

                st.session_state.sync_report = report

        except Exception as error:

            st.session_state.sync_error = str(error)

    if st.session_state.sync_error:

        st.error(
            "Historical synchronization failed: "
            + st.session_state.sync_error
        )

    if st.session_state.sync_report is not None:

        report = st.session_state.sync_report

        if report.get("success"):
            st.success("Historical synchronization finished.")
        else:
            st.warning(
                "Sync finished with errors, missing data, "
                "or an exhausted request budget."
            )

        st.code(
            format_sync_report(report),
            language="text",
        )

    st.divider()

    # ------------------------------------------
    # STATISTICS COVERAGE
    # ------------------------------------------

    st.subheader("Historical statistics coverage")

    dataset_summary = get_dataset_summary()

    st.write(
        f"Matches in historical dataset: "
        f"**{dataset_summary['matches']}**"
    )

    coverage_rows = []

    for target, values in dataset_summary["targets"].items():

        coverage_rows.append({
            "Market": market_label(target),
            "Available records": values["available"],
            "Missing records": values["missing"],
        })

    st.dataframe(
        coverage_rows,
        use_container_width=True,
        hide_index=True,
    )

    st.caption(
        "A match stored in the database is not necessarily a match "
        "with usable corners or yellow-card statistics. Check the "
        "available-record counts before relying on a prediction."
    )

    st.divider()

    # ------------------------------------------
    # DATA LIMITATIONS
    # ------------------------------------------

    st.subheader("Current analysis limitations")

    st.markdown(
        """
        - Predictions use only historical statistics already saved
          in the local database.
        - Missing statistics are not treated as zero.
        - Matches dated on or after the selected fixture date are excluded.
        - Recent form and home/away splits are calculated from available
          historical observations.
        - Head-to-head results are shown as evidence, not added as an
          independent adjustment to expected values.
        - Referee, injuries, lineups, weather, possession and tactical
          information are not included unless reliable data collection
          is added for them.
        - Probability estimates have not yet been proven calibrated.
        """
    )


# ==================================================
# FOOTER
# ==================================================

st.divider()

st.caption(
    "Corners & Cards Edge · Statistical analysis build"
)


# ==================================================
# API RESPONSE DIAGNOSTIC
# ==================================================

st.divider()

st.header("API Response Diagnostic")

st.write(
    "Inspect the actual GOAL API statistics and event responses "
    "for one historical match. This diagnostic does not change "
    "or save any statistics."
)

diagnostic_matches = [
    match for match in stored_matches
    if match.get("fixture_id")
]

if diagnostic_matches and api_key_configured:

    selected_diagnostic_id = st.selectbox(
        "Choose a historical match",
        options=[
            str(match["fixture_id"])
            for match in diagnostic_matches
        ],
        format_func=lambda fixture_id: next(
            (
                f"{match.get('home_team')} vs "
                f"{match.get('away_team')} | "
                f"{match.get('match_date')} | "
                f"ID: {fixture_id}"
                for match in diagnostic_matches
                if str(match["fixture_id"]) == fixture_id
            ),
            fixture_id,
        ),
        key="diagnostic_fixture_id",
    )

    if st.button(
        "Inspect Raw API Statistics and Events",
        type="primary",
        use_container_width=True,
    ):

        diagnostic_results = {}

        try:

            client = client_from_streamlit_secrets()

            with st.spinner("Retrieving raw API responses..."):

                # Full-match statistics
                try:
                    diagnostic_results["full_match_statistics"] = (
                        client.get_fixture_statistics(
                            selected_diagnostic_id,
                            half="full",
                        )
                    )
                except Exception as error:
                    diagnostic_results["full_match_statistics_error"] = (
                        str(error)
                    )

                # First-half statistics
                try:
                    diagnostic_results["first_half_statistics"] = (
                        client.get_fixture_statistics(
                            selected_diagnostic_id,
                            half="1half",
                        )
                    )
                except Exception as error:
                    diagnostic_results["first_half_statistics_error"] = (
                        str(error)
                    )

                # Match events
                try:
                    diagnostic_results["events_and_cards"] = (
                        client.get_fixture_events(
                            selected_diagnostic_id,
                        )
                    )
                except Exception as error:
                    diagnostic_results["events_and_cards_error"] = (
                        str(error)
                    )

            st.session_state.diagnostic_results = diagnostic_results
            st.session_state.diagnostic_error = None

        except Exception as error:

            st.session_state.diagnostic_error = str(error)
            st.session_state.diagnostic_results = None

    if st.session_state.diagnostic_error:

        st.error(
            "Diagnostic connection failed: "
            + st.session_state.diagnostic_error
        )

    if st.session_state.diagnostic_results is not None:

        results = st.session_state.diagnostic_results

        st.success(
            "Diagnostic requests finished. "
            "Check each response below."
        )

        st.caption(
            f"Fixture ID inspected: {selected_diagnostic_id}"
        )

        with st.expander(
            "1. Full-match statistics response",
            expanded=True,
        ):

            if "full_match_statistics_error" in results:
                st.error(results["full_match_statistics_error"])
            else:
                st.json(results.get("full_match_statistics"))

        with st.expander(
            "2. First-half statistics response",
            expanded=True,
        ):

            if "first_half_statistics_error" in results:
                st.error(results["first_half_statistics_error"])
            else:
                st.json(results.get("first_half_statistics"))

        with st.expander(
            "3. Events and cards response",
            expanded=True,
        ):

            if "events_and_cards_error" in results:
                st.error(results["events_and_cards_error"])
            else:
                st.json(results.get("events_and_cards"))

else:

    st.warning(
        "No stored matches with fixture IDs are available, "
        "or the API key is not configured."
    )
