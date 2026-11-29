
"""Collect and store corners and yellow-card statistics.

Statistics endpoint is the primary source for both corners and
yellow cards. The events endpoint is used only as a fallback
when yellow-card statistics are absent.

The match-wide events response is fetched at most once per fixture
and reused for full-match and first-half extraction.

Missing values remain None.
Original API responses are preserved for local diagnostics.
"""

from typing import Any, Dict, List, Optional

from api_client import GoalAPIError
from data_manager import save_statistics
from raw_response_store import save_raw_api_response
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
    def _extract_statistic_records(
        payload: Any,
        period: str,
    ) -> List[Dict[str, Any]]:
        """Extract corners and yellow cards without duplicates."""

        extracted = extract_statistics(
            payload,
            period=period,
        )

        unique_records = {}

        for item in extracted:
            metric = item.get("name")

            if metric not in {"corners", "yellow_cards"}:
                continue

            record = {
                "name": metric,
                "home": item.get("home"),
                "away": item.get("away"),
            }

            existing = unique_records.get(metric)

            if existing is None:
                unique_records[metric] = record

            elif (
                existing.get("home") is None
                or existing.get("away") is None
            ) and (
                record.get("home") is not None
                and record.get("away") is not None
            ):
                unique_records[metric] = record

        return list(unique_records.values())

    @staticmethod
    def _extract_card_records(
        events_payload: Any,
        period: str,
    ) -> List[Dict[str, Any]]:
        """Fallback: count explicitly identified yellow-card events."""

        identified_cards = extract_yellow_cards_from_events(
            events_payload
        )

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
        events_cache: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Collect one period, optionally reusing a fixture events response."""

        report = {
            "fixture_id": str(fixture_id),
            "period": period,
            "statistics_received": False,
            "raw_statistics_saved": False,
            "raw_events_saved": False,
            "events_response_reused": False,
            "corners_saved": False,
            "yellow_cards_saved": False,
            "events_fallback_used": False,
            "errors": [],
        }

        if period not in self.PERIODS:
            report["errors"].append(
                f"Unsupported period: {period}"
            )
            return report

        if events_cache is None:
            events_cache = {
                "attempted": False,
                "payload": None,
                "error": None,
            }

        api_half = self.PERIODS[period]
        statistic_records = []

        # 1. Retrieve statistics and preserve the original response.
        try:
            statistics_payload = self.api.get_fixture_statistics(
                fixture_id,
                half=api_half,
            )

            report["statistics_received"] = True

            save_raw_api_response(
                fixture_id=str(fixture_id),
                period=period,
                source="statistics",
                raw_data=statistics_payload,
            )

            report["raw_statistics_saved"] = True

            statistic_records = self._extract_statistic_records(
                statistics_payload,
                period,
            )

            if statistic_records:
                save_statistics(
                    fixture_id=str(fixture_id),
                    period=period,
                    statistics=statistic_records,
                )

                saved_metrics = {
                    item["name"] for item in statistic_records
                }

                report["corners_saved"] = (
                    "corners" in saved_metrics
                )

                report["yellow_cards_saved"] = (
                    "yellow_cards" in saved_metrics
                )

        except GoalAPIError as exc:
            report["errors"].append(
                f"Statistics API error: {exc}"
            )

        except Exception as exc:
            report["errors"].append(
                f"Statistics processing/storage error: {exc}"
            )

        # 2. Use the match-wide events response only when needed.
        has_yellow_card_statistic = any(
            item.get("name") == "yellow_cards"
            for item in statistic_records
        )

        if not has_yellow_card_statistic:
            report["events_fallback_used"] = True

            if not events_cache["attempted"]:
                events_cache["attempted"] = True

                try:
                    events_payload = self.api.get_fixture_events(
                        fixture_id
                    )

                    events_cache["payload"] = events_payload

                    # Store the match-wide feed once under "full".
                    save_raw_api_response(
                        fixture_id=str(fixture_id),
                        period="full",
                        source="events",
                        raw_data=events_payload,
                    )

                    report["raw_events_saved"] = True

                except GoalAPIError as exc:
                    events_cache["error"] = str(exc)

                    report["errors"].append(
                        f"Events API error: {exc}"
                    )

                except Exception as exc:
                    events_cache["error"] = str(exc)

                    report["errors"].append(
                        f"Events processing/storage error: {exc}"
                    )

            else:
                report["events_response_reused"] = (
                    events_cache["payload"] is not None
                )

            events_payload = events_cache["payload"]

            if events_payload is not None:
                try:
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

                except Exception as exc:
                    report["errors"].append(
                        f"Events processing/storage error: {exc}"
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

        # Share one events response between both periods.
        events_cache = {
            "attempted": False,
            "payload": None,
            "error": None,
        }

        for period in ("full", "first_half"):
            result = self.collect_period(
                fixture_id=str(fixture_id),
                period=period,
                events_cache=events_cache,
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
            f"  Raw statistics saved: {result.get('raw_statistics_saved')}",
            f"  Raw events saved: {result.get('raw_events_saved')}",
            f"  Events response reused: {result.get('events_response_reused')}",
            f"  Corners saved: {result.get('corners_saved')}",
            f"  Yellow cards saved: {result.get('yellow_cards_saved')}",
            f"  Events fallback used: {result.get('events_fallback_used')}",
        ])

    errors = report.get("errors", [])

    if errors:
        lines.extend(["", "Errors:"])

        for error in errors:
            lines.append(f"- {error}")

    return "\n".join(lines)
    
