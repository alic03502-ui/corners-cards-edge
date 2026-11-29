
import streamlit as st
from datetime import date, timedelta

from api_client import client_from_streamlit_secrets
from data_manager import get_database_summary
from dataset_builder import get_dataset_summary
from model_trainer import train_models, get_model_summary
from historical_sync import (
    sync_historical_data,
    format_sync_report,
)


# --------------------------------------------------
# PAGE CONFIGURATION
# --------------------------------------------------

st.set_page_config(
    page_title="Corners & Cards Edge",
    page_icon="⚽",
    layout="wide",
    initial_sidebar_state="expanded",
)


# --------------------------------------------------
# APP HEADER
# --------------------------------------------------

st.title("⚽ Corners & Cards Edge")

st.caption(
    "Football analysis for corner and yellow-card markets"
)


# --------------------------------------------------
# API KEY CHECK
# This does not send API requests.
# --------------------------------------------------

api_key_configured = False

try:
    client_from_streamlit_secrets()
    api_key_configured = True
except Exception:
    api_key_configured = False


# --------------------------------------------------
# SESSION STATE
# --------------------------------------------------

if "training_result" not in st.session_state:
    st.session_state.training_result = None

if "training_error" not in st.session_state:
    st.session_state.training_error = None

if "sync_report" not in st.session_state:
    st.session_state.sync_report = None

if "sync_error" not in st.session_state:
    st.session_state.sync_error = None


# --------------------------------------------------
# SIDEBAR FILTERS
# --------------------------------------------------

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

    st.caption("Data connection")

    if api_key_configured:
        st.success("GOAL API key configured")
        st.caption("API connection has not been tested.")
    else:
        st.info("GOAL API key not configured")

    st.caption(
        "API requests are only made when you explicitly "
        "start a synchronization."
    )


# --------------------------------------------------
# OVERVIEW
# --------------------------------------------------

col1, col2, col3 = st.columns(3)

col1.metric("Market", market_family)

col2.metric("Mode", match_mode)

col3.metric(
    "Selection",
    f"{period} · {team_scope}",
)

st.divider()


# --------------------------------------------------
# HELPER: MARKET LABEL
# --------------------------------------------------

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


# --------------------------------------------------
# MAIN TABS
# --------------------------------------------------

fixtures_tab, predictions_tab, data_tab = st.tabs(
    ["Fixtures", "Predictions", "Data & Models"]
)


# --------------------------------------------------
# FIXTURES
# --------------------------------------------------

with fixtures_tab:

    st.subheader(f"{match_mode} fixtures")

    st.info(
        "Fixtures will appear here after GOAL API "
        "connection and data validation."
    )

    st.caption(
        "API fixture retrieval is not enabled yet."
    )


# --------------------------------------------------
# PREDICTIONS
# --------------------------------------------------

with predictions_tab:

    st.subheader("Market predictions")

    st.info(
        "Expected-count predictions will appear here "
        "after historical data is collected and models "
        "are trained."
    )

    st.caption(
        "Prediction probabilities, fair odds, and live "
        "predictions are not available yet."
    )

    if st.session_state.training_result is None:

        st.warning(
            "Train the models in the Data & Models tab first."
        )

    else:

        reports = st.session_state.training_result.get(
            "reports", {}
        )

        prediction_rows = []

        for target, report in reports.items():

            prediction_rows.append({
                "Market": market_label(target),
                "Model status": report.get("status"),
                "Training rows": report.get(
                    "training_rows", 0
                ),
                "Testing rows": report.get(
                    "testing_rows", 0
                ),
            })

        st.dataframe(
            prediction_rows,
            use_container_width=True,
            hide_index=True,
        )


# --------------------------------------------------
# DATA AND MODELS
# --------------------------------------------------

with data_tab:

    st.subheader("Data and model status")

    # --------------------------------------------------
    # DATABASE OVERVIEW
    # --------------------------------------------------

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

    # --------------------------------------------------
    # API STATUS
    # --------------------------------------------------

    st.subheader("API connection")

    if api_key_configured:

        st.success("GOAL API key is configured.")

    else:

        st.warning(
            "GOAL API key has not been configured."
        )

    st.caption(
        "The API connection and endpoint coverage "
        "have not been tested."
    )

    st.divider()

    # --------------------------------------------------
    # HISTORICAL DATA SYNCHRONIZATION
    # --------------------------------------------------

    st.subheader("Historical Data Sync")

    st.write(
        "Import completed matches and collect their "
        "full-match and first-half corner and yellow-card "
        "statistics."
    )

    st.warning(
        "GOAL API endpoints and response formats have "
        "not yet been verified. Start with a limited "
        "date range. Synchronization makes real API requests."
    )

    default_end = date.today()

    default_start = default_end - timedelta(days=30)

    selected_dates = st.date_input(
        "Historical date range",
        value=(default_start, default_end),
        key="historical_sync_dates",
    )

    if isinstance(selected_dates, (tuple, list)) and len(selected_dates) == 2:

        sync_start, sync_end = selected_dates

    else:

        sync_start = None
        sync_end = None

    st.caption(
        "Safety limit: up to 100 fixtures per synchronization."
    )

    if st.button(
        "Start Historical Data Sync",
        type="primary",
        use_container_width=True,
        disabled=(
            not api_key_configured
            or sync_start is None
            or sync_end is None
            or sync_start > sync_end
        ),
    ):

        st.session_state.sync_error = None
        st.session_state.sync_report = None

        try:

            with st.spinner(
                "Importing matches and collecting statistics..."
            ):

                api_client = client_from_streamlit_secrets()

                report = sync_historical_data(
                    api_client=api_client,
                    date_from=sync_start.isoformat(),
                    date_to=sync_end.isoformat(),
                    page_size=100,
                    max_pages=20,
                    max_fixtures=100,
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

            st.success(
                "Historical synchronization completed."
            )

        else:

            st.warning(
                "Synchronization finished with errors "
                "or incomplete results."
            )

        st.code(
            format_sync_report(report),
            language="text",
        )

    st.divider()

    # --------------------------------------------------
    # HISTORICAL DATA COVERAGE
    # --------------------------------------------------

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

    # --------------------------------------------------
    # MODEL TRAINING
    # --------------------------------------------------

    st.subheader("Model training")

    st.write(
        "Train separate models for each of the 12 "
        "corners and yellow-card markets."
    )

    st.warning(
        "Training uses only matches marked as completed. "
        "Results depend on the quality and coverage of "
        "the historical data."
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

        except Exception as error:

            st.session_state.training_result = None

            st.session_state.training_error = str(error)

    # --------------------------------------------------
    # TRAINING ERRORS
    # --------------------------------------------------

    if st.session_state.training_error:

        st.error(
            "Model training failed: "
            + st.session_state.training_error
        )

    # --------------------------------------------------
    # TRAINING REPORT
    # --------------------------------------------------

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

        for target, report in result.get(
            "reports", {}
        ).items():

            status = report.get("status")

            if status == "trained":

                usable_rows = (
                    report.get("training_rows", 0)
                    + report.get("testing_rows", 0)
                )

                model_mae = report.get("mae")

                baseline_mae = report.get("baseline_mae")

                beats_baseline = (
                    "Yes"
                    if report.get("beats_baseline")
                    else "No"
                )

                training_rows = report.get(
                    "training_rows"
                )

                testing_rows = report.get(
                    "testing_rows"
                )

            else:

                usable_rows = report.get(
                    "training_rows", 0
                )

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
            "Models are currently held in Streamlit session "
            "memory. They are not permanently saved and may "
            "need to be trained again after a restart."
        )


# --------------------------------------------------
# FOOTER
# --------------------------------------------------

st.divider()

st.caption(
    "Corners & Cards Edge · Model development build"
)

