
"""Collect and store corners and yellow-card statistics.

Important:
- API requests happen only when a collection method is called.
- Missing statistics are never converted to zero.
- Yellow cards are counted only when explicitly identified.
- Actual GOAL API response structures still need verification.
"""

from typing import Any, Dict, List

from api_client import GoalAPIError
from data_manager import save_statistics
from data_processor import (
    count_yellow_cards,
    extract_statistics,
    extract_yellow_cards_from_events,
)


class StatisticsCollector:
    """Collect match statistics and save them to SQLite."""

    PERIODS = {
        "full": "full",
        "first_half": "1half",
    }

    def __init__(self, api_client):
        self.api = api_client

    @staticmethod
    def _extract_corner_records(
        payload: Any,
        period: str,
    ) -> List[Dict[str, Any]]:
        """Extract recognized corner statistics."""

        extracted = extract_statistics(
            payload,
            period=period,
        )

        records = []

        for item in extracted:
            if item.get("name") != "corners":
                continue

            records.append({
                "name": "corners",
                "home": item.get("home"),
                "away": item.get("away"),
            })

        return records

    @staticmethod
    def _extract_card_records(
        events_payload: Any,
        period: str,
    ) -> List[Dict[str, Any]]:
        """Count explicitly identified yellow cards."""

        identified_cards = extract_yellow_cards_from_events(
            events_payload
        )

        # Do not claim a zero-card match when no yellow cards
        # were actually identified in the event data.
        if not identified_cards:
            return []

        counts = count_yellow_cards(
            events_payload,
            period=period,
        )

        if (
            counts["home"] is None
            or counts["away"] is None
        ):
            return []

        return [{
            "name": "yellow_cards",
            "home": counts["home"],
            "away": counts["away"],
        }]

    def collect_period(
        self,
        fixture_id: str,
        period: str,
    ) -> Dict[str, Any]:
        """Collect corners and yellow cards for one match period."""

        report = {
            "fixture_id": str(fixture_id),
            "period": period,
            "statistics_received": False,
            "corners_saved": False,
            "yellow_cards_saved": False,
            "errors": [],
        }

        if period not in self.PERIODS:
            report["errors"].append(
                f"Unsupported period: {period}"
            )
            return report

        api_half = self.PERIODS[period]

        # 1. Retrieve match statistics, including corners.
        try:
            statistics_payload = self.api.get_fixture_statistics(
                fixture_id,
                half=api_half,
            )

            report["statistics_received"] = True

            corner_records = self._extract_corner_records(
                statistics_payload,
                period,
            )

            if corner_records:
                save_statistics(
                    fixture_id=str(fixture_id),
                    period=period,
                    statistics=corner_records,
                )

                report["corners_saved"] = True

        except GoalAPIError as exc:
            report["errors"].append(
                f"Statistics API error: {exc}"
            )

        except Exception as exc:
            report["errors"].append(
                f"Statistics processing error: {exc}"
            )

        # 2. Retrieve match events to identify yellow cards.
        # The event endpoint is called once per period here.
        # We use the same event payload to calculate both periods.
        try:
            events_payload = self.api.get_fixture_events(
                fixture_id
            )

            card_records = self._extract_card_records(
                events_payload,
                period,
            )

            if card_records:
                save_statistics(
                    fixture_id=str(fixture_id),
                    period=period,
                    statistics=card_records,
                )

                report["yellow_cards_saved"] = True

        except GoalAPIError as exc:
            report["errors"].append(
                f"Events API error: {exc}"
            )

        except Exception as exc:
            report["errors"].append(
                f"Card processing error: {exc}"
            )

        return report

    def collect_fixture(
        self,
        fixture_id: str,
    ) -> Dict[str, Any]:
        """Collect full-match and first-half statistics."""

        if not fixture_id:
            return {
                "success": False,
                "fixture_id": None,
                "periods": {},
                "errors": ["fixture_id is required."],
            }

        report = {
            "success": True,
            "fixture_id": str(fixture_id),
            "periods": {},
            "errors": [],
        }

        for period in ("full", "first_half"):
            result = self.collect_period(
                fixture_id=str(fixture_id),
                period=period,
            )

            report["periods"][period] = result

            if result["errors"]:
                report["errors"].extend(
                    result["errors"]
                )

        report["success"] = len(report["errors"]) == 0

        return report


def format_collection_report(
    report: Dict[str, Any],
) -> str:
    """Format a readable collection report."""

    lines = [
        "Statistics Collection Report",
        "----------------------------",
        f"Fixture ID: {report.get('fixture_id')}",
        f"Successful: {report.get('success', False)}",
    ]

    for period, result in report.get("periods", {}).items():
        lines.extend([
            "",
            f"{period.replace('_', ' ').title()}:",
            f"  Statistics received: {result.get('statistics_received')}",
            f"  Corners saved: {result.get('corners_saved')}",
            f"  Yellow cards saved: {result.get('yellow_cards_saved')}",
        ])

    errors = report.get("errors", [])

    if errors:
        lines.extend(["", "Errors:"])

        for error in errors:
            lines.append(f"- {error}")

    return "\n".join(lines)
