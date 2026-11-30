
"""Collect corners and yellow cards from GOAL API."""

from api_client import GoalAPIError
from data_manager import save_statistics
from raw_response_store import (
    get_raw_api_response,
    save_raw_api_response,
)
from data_processor import extract_statistics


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

    def _get_cards_payload(self, fixture_id, force_refresh=False):
        if not force_refresh:
            cached = get_raw_api_response(
                fixture_id, "full", "cards"
            )
            if cached is not None:
                return cached

        payload = self.api.get_fixture_cards(fixture_id)

        save_raw_api_response(
            fixture_id, "full", "cards", payload
        )

        return payload

    @staticmethod
    def _get_card_list(payload):
        if isinstance(payload, list):
            return payload

        if not isinstance(payload, dict):
            return None

        if isinstance(payload.get("cards"), list):
            return payload["cards"]

        data = payload.get("data")

        if isinstance(data, list):
            return data

        if isinstance(data, dict):
            if isinstance(data.get("cards"), list):
                return data["cards"]

        return None

    @staticmethod
    def _minute(value):
        if value is None:
            return None

        # Handles values such as 45, "45", and "45+2".
        import re

        match = re.search(r"\d+", str(value))

        if not match:
            return None

        return int(match.group())

    @classmethod
    def _count_cards(cls, payload, period):
        cards = cls._get_card_list(payload)

        if cards is None:
            return None

        home = 0
        away = 0

        for card in cards:
            if not isinstance(card, dict):
                continue

            card_type = str(card.get("card") or "").lower()

            if "yellow" not in card_type or "red" in card_type:
                continue

            home_fault = card.get("homeFault")
            away_fault = card.get("awayFault")

            if bool(home_fault) == bool(away_fault):
                return None

            minute = cls._minute(
                card.get("timeNum", card.get("time"))
            )

            if period == "first_half":
                if minute is None:
                    return None

                if minute > 45:
                    continue

            if home_fault:
                home += 1
            else:
                away += 1

        return {
            "name": "yellow_cards",
            "home": home,
            "away": away,
        }

    def collect_fixture(self, fixture_id, force_refresh=False):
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

        cards_payload = None
        cards_loaded = False

        for period in ("full", "first_half"):
            period_report = {
                "fixture_id": str(fixture_id),
                "period": period,
                "statistics_received": False,
                "corners_saved": False,
                "yellow_cards_saved": False,
                "cards_endpoint_used": False,
                "errors": [],
            }

            # Collect normal statistics, including corners.
            try:
                cached = None

                if not force_refresh:
                    cached = get_raw_api_response(
                        str(fixture_id), period, "statistics"
                    )

                if cached is not None:
                    statistics_payload = cached
                else:
                    statistics_payload = (
                        self.api.get_fixture_statistics(
                            str(fixture_id),
                            half=self.PERIODS[period],
                        )
                    )

                    save_raw_api_response(
                        str(fixture_id),
                        period,
                        "statistics",
                        statistics_payload,
                    )

                period_report["statistics_received"] = True

                records = self._extract_statistic_records(
                    statistics_payload, period
                )

                if records:
                    save_statistics(
                        fixture_id=str(fixture_id),
                        period=period,
                        statistics=records,
                    )

                    period_report["corners_saved"] = any(
                        item["name"] == "corners"
                        and item["home"] is not None
                        and item["away"] is not None
                        for item in records
                    )

                    period_report["yellow_cards_saved"] = any(
                        item["name"] == "yellow_cards"
                        and item["home"] is not None
                        and item["away"] is not None
                        for item in records
                    )

            except Exception as exc:
                period_report["errors"].append(
                    f"Statistics error: {exc}"
                )

            # Use the dedicated cards endpoint if card data is missing.
            if not period_report["yellow_cards_saved"]:
                try:
                    if not cards_loaded:
                        cards_payload = self._get_cards_payload(
                            str(fixture_id),
                            force_refresh=force_refresh,
                        )
                        cards_loaded = True

                    period_report["cards_endpoint_used"] = True

                    card_record = self._count_cards(
                        cards_payload, period
                    )

                    if card_record is not None:
                        save_statistics(
                            fixture_id=str(fixture_id),
                            period=period,
                            statistics=[card_record],
                        )

                        period_report["yellow_cards_saved"] = True

                except Exception as exc:
                    period_report["errors"].append(
                        f"Cards API error: {exc}"
                    )

            report["periods"][period] = period_report
            report["errors"].extend(period_report["errors"])

        report["success"] = not report["errors"]
        return report
    
