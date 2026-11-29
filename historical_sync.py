
"""Coordinate historical match and statistics collection.

No API requests happen when this module is imported.
Requests happen only when sync_historical_data() is called.
"""

from typing import Any, Dict

from historical_importer import HistoricalImporter
from statistics_collector import StatisticsCollector
from data_manager import (
    get_historical_matches,
    get_match_statistics,
)


COMPLETED_STATUSES = {
    "finished",
    "complete",
    "completed",
    "ft",
    "full time",
    "full_time",
    "match finished",
    "ended",
    "after extra time",
    "aet",
    "penalties",
    "pen",
}

REQUIRED_STATISTICS = {
    ("full", "corners"),
    ("full", "yellow_cards"),
    ("first_half", "corners"),
    ("first_half", "yellow_cards"),
}


def _is_completed(match: Dict[str, Any]) -> bool:
    """Return True only for recognized completed statuses."""

    status = str(match.get("status") or "").strip().lower()
    return status in COMPLETED_STATUSES


def _date_in_range(
    match_date: Any,
    date_from: str,
    date_to: str,
) -> bool:
    """Check whether a stored match date falls in the requested range."""

    if not match_date:
        return False

    match_day = str(match_date)[:10]
    return date_from <= match_day <= date_to


def _has_complete_statistics(fixture_id: str) -> bool:
    """Check whether all four required statistic records already exist."""

    records = get_match_statistics(str(fixture_id))

    available = set()

    for record in records:
        period = record.get("period")
        metric = record.get("metric_name")

        # A record is complete only when both team values are present.
        if (
            record.get("home_value") is not None
            and record.get("away_value") is not None
        ):
            available.add((period, metric))

    return REQUIRED_STATISTICS.issubset(available)


def _fixture_is_complete(collection_report: Dict[str, Any]) -> bool:
    """Check whether collection returned all four required statistics."""

    periods = collection_report.get("periods", {})

    for period in ("full", "first_half"):
        result = periods.get(period, {})

        if not result.get("corners_saved"):
            return False

        if not result.get("yellow_cards_saved"):
            return False

    return True


def sync_historical_data(
    api_client,
    date_from: str,
    date_to: str,
    page_size: int = 100,
    max_pages: int = 20,
    max_fixtures: int = 100,
    max_inspect_fixtures: int = 150,
) -> Dict[str, Any]:
    """Find and collect up to max_fixtures complete historical matches.

    A complete match must have:
    - Full-match corners
    - Full-match yellow cards
    - First-half corners
    - First-half yellow cards

    The inspection limit protects API usage. If fewer than the target
    number of complete matches are found within that limit, the function
    reports the actual number found.
    """

    report = {
        "success": False,
        "target_reached": False,
        "date_from": date_from,
        "date_to": date_to,
        "import_report": None,
        "fixtures_found": 0,
        "fixtures_checked": 0,
        "fixtures_inspected": 0,
        "fixtures_processed": 0,
        "fixtures_complete": 0,
        "fixtures_incomplete": 0,
        "fixtures_skipped": 0,
        "inspection_limit": max_inspect_fixtures,
        "corners_saved": 0,
        "yellow_cards_saved": 0,
        "errors": [],
    }

    # Validate input before making requests.
    if not date_from or not date_to:
        report["errors"].append(
            "Both date_from and date_to are required."
        )
        return report

    if date_from > date_to:
        report["errors"].append(
            "date_from cannot be later than date_to."
        )
        return report

    if (
        page_size < 1
        or max_pages < 1
        or max_fixtures < 1
        or max_inspect_fixtures < 1
    ):
        report["errors"].append(
            "All limits must be positive."
        )
        return report

    # Step 1: Import historical results.
    importer = HistoricalImporter(api_client)

    import_report = importer.import_results(
        date_from=date_from,
        date_to=date_to,
        page_size=page_size,
        max_pages=max_pages,
    )

    report["import_report"] = import_report

    if import_report.get("errors"):
        report["errors"].extend(import_report["errors"])

    # Step 2: Read stored matches in the requested date range.
    stored_matches = get_historical_matches(limit=10000)

    eligible_matches = [
        match
        for match in stored_matches
        if _is_completed(match)
        and _date_in_range(
            match.get("match_date"),
            date_from,
            date_to,
        )
        and match.get("fixture_id")
    ]

    report["fixtures_found"] = len(eligible_matches)

    # Step 3: Prioritize fixtures already complete in the database.
    known_complete = []
    candidates_to_inspect = []

    for match in eligible_matches:
        fixture_id = str(match["fixture_id"])

        try:
            if _has_complete_statistics(fixture_id):
                known_complete.append(match)
            else:
                candidates_to_inspect.append(match)

        except Exception as exc:
            report["errors"].append(
                f"Could not inspect stored statistics for "
                f"{fixture_id}: {exc}"
            )
            candidates_to_inspect.append(match)

    # Oldest-first ordering is retained within each priority group.
    sort_key = lambda match: str(match.get("match_date") or "")

    known_complete.sort(key=sort_key)
    candidates_to_inspect.sort(key=sort_key)

    report["fixtures_complete"] = min(
        len(known_complete),
        max_fixtures,
    )

    report["fixtures_checked"] = report["fixtures_complete"]

    # If existing complete matches already meet the target,
    # no statistics API calls are needed.
    if report["fixtures_complete"] >= max_fixtures:
        report["target_reached"] = True

    else:
        collector = StatisticsCollector(api_client)

        remaining_needed = (
            max_fixtures - report["fixtures_complete"]
        )

        inspected = 0

        for match in candidates_to_inspect:

            if remaining_needed <= 0:
                break

            if inspected >= max_inspect_fixtures:
                break

            fixture_id = str(match["fixture_id"])

            inspected += 1
            report["fixtures_inspected"] += 1
            report["fixtures_checked"] += 1

            try:
                collection_report = collector.collect_fixture(
                    fixture_id
                )

                report["fixtures_processed"] += 1

                for period_result in collection_report.get(
                    "periods", {}
                ).values():

                    if period_result.get("corners_saved"):
                        report["corners_saved"] += 1

                    if period_result.get("yellow_cards_saved"):
                        report["yellow_cards_saved"] += 1

                if collection_report.get("errors"):
                    report["errors"].extend([
                        f"Fixture {fixture_id}: {error}"
                        for error in collection_report["errors"]
                    ])

                # Verify the actual saved database records.
                if _has_complete_statistics(fixture_id):
                    report["fixtures_complete"] += 1
                    remaining_needed -= 1
                else:
                    report["fixtures_incomplete"] += 1

            except Exception as exc:
                report["fixtures_incomplete"] += 1
                report["errors"].append(
                    f"Fixture {fixture_id}: {exc}"
                )

        report["target_reached"] = (
            report["fixtures_complete"] >= max_fixtures
        )

    report["fixtures_skipped"] = max(
        0,
        report["fixtures_found"] - report["fixtures_checked"],
    )

    # Success means the sync ran without errors.
    # target_reached separately confirms whether the requested
    # number of complete matches was actually found.
    report["success"] = len(report["errors"]) == 0

    return report


def format_sync_report(
    report: Dict[str, Any],
) -> str:
    """Format the historical synchronization report."""

    lines = [
        "Historical Synchronization Report",
        "---------------------------------",
        f"Date range: {report.get('date_from')} "
        f"to {report.get('date_to')}",
        f"Eligible completed fixtures: "
        f"{report.get('fixtures_found', 0)}",
        f"Fixtures checked: {report.get('fixtures_checked', 0)}",
        f"Fixtures inspected through API: "
        f"{report.get('fixtures_inspected', 0)}",
        f"Fixtures processed through API: "
        f"{report.get('fixtures_processed', 0)}",
        f"Complete fixtures found: "
        f"{report.get('fixtures_complete', 0)}",
        f"Incomplete fixtures: "
        f"{report.get('fixtures_incomplete', 0)}",
        f"Fixtures not checked: "
        f"{report.get('fixtures_skipped', 0)}",
        f"Inspection limit: "
        f"{report.get('inspection_limit', 0)}",
        f"Target of 100 complete fixtures reached: "
        f"{report.get('target_reached', False)}",
        f"Statistics records saved for corners: "
        f"{report.get('corners_saved', 0)}",
        f"Statistics records saved for yellow cards: "
        f"{report.get('yellow_cards_saved', 0)}",
        f"Sync completed without errors: "
        f"{report.get('success', False)}",
    ]

    import_report = report.get("import_report") or {}

    lines.extend([
        "",
        "Historical import:",
        f"  Matches saved: {import_report.get('matches_saved', 0)}",
        f"  Records received: {import_report.get('records_received', 0)}",
    ])

    errors = report.get("errors", [])

    if errors:
        lines.extend(["", "Errors:"])

        for error in errors:
            lines.append(f"- {error}")

    return "\n".join(lines)
