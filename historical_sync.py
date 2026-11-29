
"""Coordinate historical match and statistics collection.

No API requests happen when this module is imported.
Requests happen only when sync_historical_data() is called.
"""

from typing import Any, Dict

from historical_importer import HistoricalImporter
from statistics_collector import StatisticsCollector
from data_manager import get_historical_matches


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


def sync_historical_data(
    api_client,
    date_from: str,
    date_to: str,
    page_size: int = 100,
    max_pages: int = 20,
    max_fixtures: int = 100,
) -> Dict[str, Any]:
    """Import historical results and collect their statistics.

    API requests are made only when this function is called.

    Dates must use YYYY-MM-DD format.
    """

    report = {
        "success": False,
        "date_from": date_from,
        "date_to": date_to,
        "import_report": None,
        "fixtures_found": 0,
        "fixtures_processed": 0,
        "fixtures_skipped": 0,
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

    if page_size < 1 or max_pages < 1 or max_fixtures < 1:
        report["errors"].append(
            "page_size, max_pages, and max_fixtures "
            "must be positive."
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
        report["errors"].extend(
            import_report["errors"]
        )

    # Step 2: Read stored matches in the requested date range.
    stored_matches = get_historical_matches(
        limit=10000
    )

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

    # Process oldest fixtures first.
    eligible_matches.sort(
        key=lambda match: str(match.get("match_date") or "")
    )

    report["fixtures_found"] = len(eligible_matches)

    selected_matches = eligible_matches[:max_fixtures]

    report["fixtures_skipped"] = (
        len(eligible_matches) - len(selected_matches)
    )

    # Step 3: Collect statistics for each selected fixture.
    collector = StatisticsCollector(api_client)

    for match in selected_matches:

        fixture_id = str(match["fixture_id"])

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

        except Exception as exc:
            report["errors"].append(
                f"Fixture {fixture_id}: {exc}"
            )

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
        f"Fixtures found: {report.get('fixtures_found', 0)}",
        f"Fixtures processed: {report.get('fixtures_processed', 0)}",
        f"Fixtures skipped: {report.get('fixtures_skipped', 0)}",
        f"Statistics records saved for corners: "
        f"{report.get('corners_saved', 0)}",
        f"Statistics records saved for yellow cards: "
        f"{report.get('yellow_cards_saved', 0)}",
        f"Successful: {report.get('success', False)}",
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
