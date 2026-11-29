
import streamlit as st

from api_client import client_from_streamlit_secrets


st.set_page_config(
    page_title="Corners & Cards Edge",
    page_icon="⚽",
    layout="wide",
    initial_sidebar_state="expanded",
)

st.title("⚽ Corners & Cards Edge")
st.caption("Football analysis for corner and yellow-card markets")

# API client setup.
# This only loads the configured key. It does NOT send API requests.

api_client = None
api_key_configured = False

try:
    api_client = client_from_streamlit_secrets()
    api_key_configured = True
except ValueError:
    api_client = None


# Sidebar filters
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
        st.caption("API connection has not been tested yet.")
    else:
        st.info("GOAL API key will be configured later")

    st.caption("No API requests are being made yet.")


# Dashboard overview
col1, col2, col3 = st.columns(3)

col1.metric("Market", market_family)
col2.metric("Mode", match_mode)
col3.metric("Selection", f"{period} · {team_scope}")

st.divider()


# Main dashboard tabs
fixtures_tab, predictions_tab, data_tab = st.tabs(
    ["Fixtures", "Predictions", "Data status"]
)


# Fixtures
with fixtures_tab:
    st.subheader(f"{match_mode} fixtures")

    st.info(
        "Fixtures will appear here after we connect the GOAL API."
    )

    st.dataframe(
        [],
        use_container_width=True,
        hide_index=True,
    )


# Predictions
with predictions_tab:
    st.subheader("Market predictions")

    markets = [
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

    st.info(
        "Prediction probabilities and fair odds will be added "
        "after we establish the available data."
    )

    st.dataframe(
        {
            "Market": markets,
            "Status": ["Not modelled yet"] * len(markets),
        },
        use_container_width=True,
        hide_index=True,
    )


# Data status
with data_tab:
    st.subheader("Data and model status")

    if api_key_configured:
        st.success("API key is available.")
    else:
        st.warning("API key has not been configured.")

    st.warning("API coverage has not been tested yet.")

    st.write("""
    - GOAL API client: integrated
    - GOAL API requests: not enabled yet
    - Historical corners: not verified
    - Historical yellow cards: not verified
    - First-half statistics: not verified
    - Live statistics and events: not verified
    - Prediction models: not built yet
    """)


st.divider()
st.caption("Corners & Cards Edge · Foundation build")