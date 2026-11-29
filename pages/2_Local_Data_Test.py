
import streamlit as st

from statistics_collector import StatisticsCollector
from data_manager import save_statistics, get_match_statistics


st.set_page_config(
    page_title="Local Yellow Card Test",
    page_icon="🧪",
)

st.title("🧪 Local Statistics Extraction Test")

st.warning(
    "This test uses saved sample data only. "
    "It does not contact the GOAL API."
)

FIXTURE_ID = "cmwmn0txe5vnvod084ehpw5j4"

# Exact relevant statistics from the two responses
# you supplied for this fixture.

full_payload = {
    "success": True,
    "fixtureId": FIXTURE_ID,
    "data": {
        "match": {
            "fullTime": [
                {"type": "Corners", "home": "1", "away": "4"},
                {"type": "Yellow Cards", "home": "2", "away": "1"},
            ]
        }
    },
}

first_half_payload = {
    "success": True,
    "fixtureId": FIXTURE_ID,
    "data": {
        "match": {
            "firstHalf": [
                {"type": "Corners", "home": "0", "away": "1"},
                {"type": "Yellow Cards", "home": "1", "away": "0"},
            ]
        }
    },
}


if st.button(
    "Run Local Extraction and Database Test",
    type="primary",
    use_container_width=True,
):

    try:
        results = {}

        # Use the same extraction method as the collector.
        for period, payload in [
            ("full", full_payload),
            ("first_half", first_half_payload),
        ]:

            records = (
                StatisticsCollector._extract_statistic_records(
                    payload,
                    period,
                )
            )

            results[period] = records

            if not records:
                raise ValueError(
                    f"No statistics extracted for {period}."
                )

            # Save extracted records to the actual app database.
            save_statistics(
                fixture_id=FIXTURE_ID,
                period=period,
                statistics=records,
            )

        # Read the saved records back from SQLite.
        saved = get_match_statistics(FIXTURE_ID)

        expected = {
            ("full", "corners"): (1.0, 4.0),
            ("full", "yellow_cards"): (2.0, 1.0),
            ("first_half", "corners"): (0.0, 1.0),
            ("first_half", "yellow_cards"): (1.0, 0.0),
        }

        actual = {}

        for item in saved:
            key = (
                item["period"],
                item["metric_name"],
            )

            actual[key] = (
                item["home_value"],
                item["away_value"],
            )

        st.subheader("Database verification")

        all_passed = True

        for key, expected_values in expected.items():

            actual_values = actual.get(key)

            passed = actual_values == expected_values

            if not passed:
                all_passed = False

            st.write(
                f"{key[0]} — {key[1]}: "
                f"{'PASS' if passed else 'FAIL'}"
            )

            st.write(
                f"Expected: {expected_values} | "
                f"Saved: {actual_values}"
            )

        if all_passed:
            st.success(
                "SUCCESS: All four statistics were extracted "
                "and saved correctly."
            )
        else:
            st.error(
                "Some statistics did not match the expected values."
            )

        st.subheader("Extracted records")

        st.json(results)

        st.subheader("Records read back from SQLite")

        st.dataframe(
            [
                {
                    "Period": item["period"],
                    "Metric": item["metric_name"],
                    "Home": item["home_value"],
                    "Away": item["away_value"],
                }
                for item in saved
                if item["metric_name"] in {
                    "corners",
                    "yellow_cards",
                }
            ],
            use_container_width=True,
            hide_index=True,
        )

    except Exception as error:
        st.error(f"Test failed: {error}")
