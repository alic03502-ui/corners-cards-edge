
import streamlit as st

st.set_page_config(
    page_title="Corners & Cards Edge",
    page_icon="⚽",
    layout="wide",
    initial_sidebar_state="expanded",
)

st.title("⚽ Corners & Cards Edge")
st.caption("Football analysis for corner and yellow-card markets")

# Dashboard foundation only.
# API integration and prediction models come in later steps.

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

    try:
        api_key_present = bool(st.secrets.get("GOAL_API_KEY", ""))
    except Exception:
        api_key_present = False

    if api_key_present:
        st.success("GOAL API key found")
    else:
        st.info("GOAL API key will be configured later")

    st.caption("API requests are not enabled yet.")

col1, col2, col3 = st.columns(3)

col1.metric("Market", market_family)
col2.metric("Mode", match_mode)
col3.metric("Selection", f"{period} · {team_scope}")

st.divider()

fixtures_tab, predictions_tab, data_tab = st.tabs(
    ["Fixtures", "Predictions", "Data status"]
)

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

with data_tab:
    st.subheader("Data and model status")
    st.warning("API coverage has not been tested yet.")

    st.write("""
    - GOAL API integration: pending
    - Historical corners: not verified
    - Historical yellow cards: not verified
    - First-half statistics: not verified
    - Live statistics and events: not verified
    - Prediction models: not built yet
    """)

st.divider()
st.caption("Corners & Cards Edge · Foundation build")
