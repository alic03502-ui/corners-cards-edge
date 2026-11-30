
import streamlit as st
from datetime import date
import math

from probability_engine import calculate_market_probabilities
from api_client import client_from_streamlit_secrets
from data_manager import get_database_summary, get_historical_matches
from dataset_builder import get_dataset_summary
from model_trainer import train_models, get_model_summary
from historical_sync import sync_todays_fixture_history, format_sync_report
from prediction_engine import predict_fixture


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
st.caption("Football analysis for corner and yellow-card markets")


# ==================================================
# SESSION STATE
# ==================================================

defaults = {
    "training_result": None,
    "training_error": None,
    "sync_report": None,
    "sync_error": None,
    "api_fixtures": [],
    "api_fixtures_error": None,
    "api_fixtures_source": None,
    "selected_api_fixture": None,
    "prediction_result": None,
    "prediction_error": None,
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
    """Return the first available value from a dictionary."""

    if not isinstance(data, dict):
        return None

    for key in keys:
        value = data.get(key)
        if value is not None and value != "":
            return value

    return None


def get_team_name(value):
    """Handle either a team name string or a nested team object."""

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
    """Convert documented and alternative fixture fields into one format."""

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
    """Read the fixture list from the API response envelope."""

    if isinstance(payload, list):
        return payload

    if not isinstance(payload, dict):
        raise ValueError("API response is not a JSON object or list.")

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
        "Inspect the raw response below."
    )


def fetch_all_date_fixtures(api_client, selected_date):
    """
    Fetch all available fixtures for a date using API pagination.

    Requests up to 20 pages of 100 fixtures each.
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
    if target.startswith("yellow_cards_"):
        metric = "Yellow cards"
        remaining = target[len("yellow_cards_"):]
    else:
        metric = "Corners"
        remaining = target[len("corners_"):]

    period_part, side = remaining.rsplit("_", 1)

    period_name = {
        "full": "Full match",
        "first_half": "First half",
    }.get(period_part, period_part)

    side_name = {
        "total": "Total",
        "home": "Home",
        "away": "Away",
    }.get(side, side)

    return f"{period_name} {side_name} {metric}"


def fixture_label(fixture):
    return (
        f"{fixture['kickoff']} | "
        f"{fixture['home_team']} vs {fixture['away_team']}"
    )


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
        "Requests are made only when you press a fetch or sync button."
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
    ["Fixtures", "Predictions", "Data & Models"]
)


# ==================================================
# FIXTURES TAB
# ==================================================

with fixtures_tab:

    st.subheader("GOAL API Fixtures")

    st.write(
        "Retrieve real live matches or fixtures scheduled for a selected date."
    )

    if match_mode == "Live":

        st.info("Live mode retrieves matches currently in play.")

        fetch_label = "Fetch Live Fixtures"
        selected_date = None

    else:

        selected_date = st.date_input(
            "Fixture date",
            value=date.today(),
            key="api_fixture_date",
        )

        fetch_label = "Fetch Fixtures for Selected Date"

    fetch_disabled = not api_key_configured

    if st.button(
        fetch_label,
        type="primary",
        use_container_width=True,
        disabled=fetch_disabled,
    ):

        st.session_state.api_fixtures = []
        st.session_state.api_fixtures_error = None
        st.session_state.selected_api_fixture = None
        st.session_state.prediction_result = None
        st.session_state.prediction_error = None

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
                        f"All available fixtures for "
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

            st.session_state.selected_api_fixture = selected_fixture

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

            info1.metric("Competition", selected_fixture["league"])
            info2.metric("Status", selected_fixture["status"])
            info3.metric("Kickoff", selected_fixture["kickoff"])

            with st.expander("Raw fixture data"):
                st.json(selected_fixture["raw"])

        else:

            st.warning(
                "Fixtures were returned, but no fixture IDs were found. "
                "Inspect the raw API response to verify its structure."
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
                f"{len(stored_matches)} stored matches available."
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
# PREDICTIONS TAB
# ==================================================

with predictions_tab:

    st.subheader("Match predictions")

    selected_fixture = st.session_state.selected_api_fixture

    if selected_fixture is None:

        st.warning(
            "First retrieve fixtures and select a match in the Fixtures tab."
        )

    elif st.session_state.training_result is None:

        st.warning(
            "You must train the models in Data & Models before generating predictions."
        )

    else:

        st.write(
            f"**{selected_fixture['home_team']} vs "
            f"{selected_fixture['away_team']}**"
        )

        if match_mode == "Live":

            st.warning(
                "These models use pre-match historical form. "
                "They do not yet adjust predictions for the current live match state."
            )

        kickoff_date = selected_fixture["kickoff"][:10]

        if st.button(
            "Generate Predictions for Selected Match",
            type="primary",
            use_container_width=True,
        ):

            st.session_state.prediction_error = None
            st.session_state.prediction_result = None

            try:

                with st.spinner("Generating market predictions..."):

                    result = predict_fixture(
                        training_result=st.session_state.training_result,
                        home_team=selected_fixture["home_team"],
                        away_team=selected_fixture["away_team"],
                        kickoff_date=kickoff_date,
                    )

                    st.session_state.prediction_result = result

            except Exception as error:

                st.session_state.prediction_error = str(error)

        if st.session_state.prediction_error:

            st.error(
                "Prediction failed: "
                + st.session_state.prediction_error
            )

        if st.session_state.prediction_result is not None:

            result = st.session_state.prediction_result

            st.success("Expected-count predictions generated.")

            col1, col2 = st.columns(2)

            col1.metric(
                "Home previous matches",
                result["home_previous_matches"],
            )

            col2.metric(
                "Away previous matches",
                result["away_previous_matches"],
            )

            # ==========================================
            # PROBABILITIES AND FAIR ODDS
            # ==========================================

            st.subheader("Probabilities and fair odds — all 12 markets")

            st.caption(
                "Choose a betting line for each market. "
                "Probabilities use a Poisson or Negative Binomial "
                "distribution. These are preliminary estimates and "
                "still require calibration testing."
            )

            probability_rows = []

            distribution_params = (
                st.session_state.training_result.get(
                    "distribution_params", {}
                )
            )

            for target, prediction in result["predictions"].items():

                expected = prediction.get("expected_value")
                params = distribution_params.get(target)

                if (
                    prediction.get("status") != "predicted"
                    or expected is None
                    or params is None
                ):

                    probability_rows.append({
                        "Market": market_label(target),
                        "Expected count": expected,
                        "Line": "—",
                        "Over probability": "Unavailable",
                        "Over fair odds": "—",
                        "Under probability": "Unavailable",
                        "Under fair odds": "—",
                    })

                    continue

                default_line = max(
                    0.5,
                    math.floor(float(expected)) + 0.5,
                )

                line = st.number_input(
                    f"{market_label(target)} — betting line",
                    min_value=0.5,
                    max_value=40.5,
                    value=float(default_line),
                    step=0.5,
                    key=f"probability_line_{target}",
                )

                calculated = calculate_market_probabilities(
                    expected_value=float(expected),
                    alpha=float(params.get("alpha", 0.0)),
                    line=float(line),
                )

                over_probability = calculated["over_probability"]
                under_probability = calculated["under_probability"]

                probability_rows.append({
                    "Market": market_label(target),
                    "Expected count": round(float(expected), 2),
                    "Line": line,
                    "Over probability": f"{over_probability:.1%}",
                    "Over fair odds": (
                        round(1.0 / over_probability, 2)
                        if over_probability > 0 else "—"
                    ),
                    "Under probability": f"{under_probability:.1%}",
                    "Under fair odds": (
                        round(1.0 / under_probability, 2)
                        if under_probability > 0 else "—"
                    ),
                })

            st.dataframe(
                probability_rows,
                use_container_width=True,
                hide_index=True,
            )

            st.caption(
                "Fair odds = 1 divided by estimated probability. "
                "They exclude bookmaker margin and are not bet "
                "recommendations. Validate calibration before staking."
            )

    st.divider()

    st.subheader("Market coverage")

    market_list = [
        "Full-match total corners",
        "Full-match home corners",
        "Full-match away corners",
        "First-half total corners",
        "First-half home corners",
        "First-half away corners",
        "Full-match total yellow cards",
        "Full-match home yellow cards",
        "Full-match away yellow cards",
        "First-half total yellow cards",
        "First-half home yellow cards",
        "First-half away yellow cards",
    ]

    st.dataframe(
        [{"Market": market} for market in market_list],
        use_container_width=True,
        hide_index=True,
    )


# ==================================================
# DATA & MODELS TAB
# ==================================================

with data_tab:

    st.subheader("Data and model status")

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

    st.subheader("API connection")

    if api_key_configured:
        st.success("GOAL API key is configured.")
    else:
        st.warning("GOAL API key has not been configured.")

    st.caption(
        "A configured key does not guarantee that every endpoint "
        "or data type is available on your subscription."
    )

    st.divider()

    # HISTORICAL DATA SYNC

    st.subheader("Today's Teams — Historical Statistics Sync")

    st.write(
        "Collect missing statistics from the previous 8 completed "
        "matches of each team playing today."
    )

    st.info(
        "First fetch today's fixtures in the Fixtures tab. "
        "This sync uses matches already stored in your database; "
        "it does not import a broad historical date range."
    )

    st.warning(
        "API safety limit: maximum 200 requests and 60 inspected "
        "matches per run. Existing cached responses are reused."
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
                "Checking today's teams and collecting missing statistics..."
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
            st.success("Today's team history sync completed.")
        else:
            st.warning(
                "Sync finished with errors, missing fixtures, "
                "or an exhausted request budget."
            )

        st.code(
            format_sync_report(report),
            language="text",
        )

    # HISTORICAL DATA COVERAGE

    st.subheader("Historical data coverage")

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

    st.divider()

    # MODEL TRAINING

    st.subheader("Model training")

    st.write(
        "Train separate models for each of the 12 "
        "corners and yellow-card markets."
    )

    if st.button(
        "Train / refresh models",
        type="primary",
        use_container_width=True,
    ):

        st.session_state.training_error = None

        try:

            with st.spinner(
                "Building features and training models..."
            ):

                st.session_state.training_result = train_models()

                st.session_state.prediction_result = None

        except Exception as error:

            st.session_state.training_result = None
            st.session_state.training_error = str(error)

    if st.session_state.training_error:

        st.error(
            "Model training failed: "
            + st.session_state.training_error
        )

    if st.session_state.training_result is not None:

        result = st.session_state.training_result
        summary = get_model_summary(result)

        st.success("Training process completed.")

        col1, col2, col3 = st.columns(3)

        col1.metric(
            "Completed matches",
            summary["completed_matches"],
        )

        col2.metric(
            "Markets trained",
            summary["markets_trained"],
        )

        col3.metric(
            "Markets beating baseline",
            summary["markets_beating_baseline"],
        )

        st.divider()

        st.subheader("Market evaluation report")

        report_rows = []

        for target, report in result.get("reports", {}).items():

            status = report.get("status")

            if status == "trained":

                usable_rows = (
                    report.get("training_rows", 0)
                    + report.get("testing_rows", 0)
                )

                model_mae = report.get("mae")
                baseline_mae = report.get("baseline_mae")

                beats_baseline = (
                    "Yes" if report.get("beats_baseline") else "No"
                )

                training_rows = report.get("training_rows")
                testing_rows = report.get("testing_rows")

            else:

                usable_rows = report.get("training_rows", 0)
                model_mae = None
                baseline_mae = None
                beats_baseline = "Not evaluated"
                training_rows = None
                testing_rows = None

            report_rows.append({
                "Market": market_label(target),
                "Status": status,
                "Usable rows": usable_rows,
                "Training rows": training_rows,
                "Testing rows": testing_rows,
                "Model MAE": model_mae,
                "Baseline MAE": baseline_mae,
                "Beats baseline": beats_baseline,
            })

        st.dataframe(
            report_rows,
            use_container_width=True,
            hide_index=True,
        )

        st.caption(
            "MAE means Mean Absolute Error. Lower is better. "
            "Beating the baseline is an initial comparison, "
            "not proof of profitable predictions."
        )

        st.info(
            "Models are held in Streamlit session memory. "
            "They are not permanently saved and may need to be "
            "trained again after a restart."
        )


# ==================================================
# FOOTER
# ==================================================

st.divider()

st.caption(
    "Corners & Cards Edge · Model development build"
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