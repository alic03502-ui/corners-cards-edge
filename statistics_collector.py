
"""Collect corners and yellow cards with optional fresh API requests."""

from typing import Any, Dict, List

from api_client import GoalAPIError
from data_manager import save_statistics
from raw_response_store import (
    get_raw_api_response,
    save_raw_api_response,
)
from data_processor import (
    count_yellow_cards,
    extract_statistics,
    extract_yellow_cards_from_events,
)


class StatisticsCollector:
    PERIODS = {
        "full": "full",
        "first_half": "1half",
    }

    def __init__(self, api_client):
        self.api = api_client

    @staticmethod
    def _extract_statistic_records(payload, period):
        extracted = extract_statistics(payload, period=period)
        unique = {}

        for item in extracted:
            metric = item.get("name")

            if metric not in {"corners", "yellow_cards"}:
                continue

            record = {
                "name": metric,
                "home": item.get("home"),
                "away": item.get("away"),
            }

            previous = unique.get(metric)

            if previous is None or (
                (
                    previous.get("home") is None
                    or previous.get("away") is None
                )
                and record["home"] is not None
                and record["away"] is not None
            ):
                unique[metric] = record

        return list(unique.values())

    @staticmethod
    def _extract_card_records(events_payload, period):
        identified = extract_yellow_cards_from_events(
            events_payload
        )

        if not identified:
            return []

        counts = count_yellow_cards(
            events_payload,
            period=period,
        )

        if counts["home"] is None or counts["away"] is None:
            return []

        return [{
            "name": "yellow_cards",
            "home": counts["home"],
            "away": counts["away"],
        }]

    def _get_statistics_payload(
        self,
        fixture_id,
        period,
        force_refresh=False,
    ):
        if not force_refresh:
            cached = get_raw_api_response(
                fixture_id, period, "statistics"
            )

            if cached is not None:
                return cached, True

        payload = self.api.get_fixture_statistics(
            fixture_id,
            half=self.PERIODS[period],
        )

        save_raw_api_response(
            fixture_id, period, "statistics", payload
        )

        return payload, False

    def _get_events_payload(
        self,
        fixture_id,
        force_refresh=False,
    ):
        if not force_refresh:
            cached = get_raw_api_response(
                fixture_id, "full", "events"
            )

            if cached is not None:
                return cached, True

        payload = self.api.get_fixture_events(fixture_id)

        save_raw_api_response(
            fixture_id, "full", "events", payload
        )

        return payload, False

    def collect_period(
        self,
        fixture_id,
        period,
        events_cache,
        force_refresh=False,
    ):
        report = {
            "fixture_id": str(fixture_id),
            "period": period,
            "statistics_received": False,
            "statistics_cache_used": False,
            "events_cache_used": False,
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

        statistic_records = []

        try:
            payload, cache_used = self._get_statistics_payload(
                str(fixture_id),
                period,
                force_refresh=force_refresh,
            )

            report["statistics_received"] = True
            report["statistics_cache_used"] = cache_used

            statistic_records = self._extract_statistic_records(
                payload, period
            )

            if statistic_records:
                save_statistics(
                    fixture_id=str(fixture_id),
                    period=period,
                    statistics=statistic_records,
                )

                saved = {
                    item["name"] for item in statistic_records
                }

                report["corners_saved"] = "corners" in saved

                report["yellow_cards_saved"] = (
                    "yellow_cards" in saved
                    and any(
                        item["name"] == "yellow_cards"
                        and item["home"] is not None
                        and item["away"] is not None
                        for item in statistic_records
                    )
                )

        except GoalAPIError as exc:
            report["errors"].append(
                f"Statistics API error: {exc}"
            )
        except Exception as exc:
            report["errors"].append(
                f"Statistics error: {exc}"
            )

        has_complete_cards = any(
            item.get("name") == "yellow_cards"
            and item.get("home") is not None
            and item.get("away") is not None
            for item in statistic_records
        )

        if not has_complete_cards:
            report["events_fallback_used"] = True

            try:
                if not events_cache.get("loaded"):
                    events_payload, cache_used = (
                        self._get_events_payload(
                            str(fixture_id),
                            force_refresh=force_refresh,
                        )
                    )

                    events_cache["payload"] = events_payload
                    events_cache["loaded"] = True
                    events_cache["cache_used"] = cache_used
                else:
                    events_payload = events_cache.get("payload")
                    cache_used = events_cache.get(
                        "cache_used", False
                    )

                report["events_cache_used"] = cache_used

                if events_payload is not None:
                    card_records = self._extract_card_records(
                        events_payload, period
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
                    f"Events error: {exc}"
                )

        return report

    def collect_fixture(
        self,
        fixture_id,
        force_refresh=False,
    ):
        if not fixture_id:
            return {
                "success": False,
                "fixture_id": None,
                "periods": {},
                "errors": ["fixture_id is required."],
            }

        events_cache = {
            "loaded": False,
            "payload": None,
        }

        report = {
            "success": True,
            "fixture_id": str(fixture_id),
            "periods": {},
            "errors": [],
        }

        for period in ("full", "first_half"):
            result = self.collect_period(
                str(fixture_id),
                period,
                events_cache,
                force_refresh=force_refresh,
            )

            report["periods"][period] = result
            report["errors"].extend(result["errors"])

        report["success"] = not report["errors"]

        return report
    
