
"""Historical collection with a strict API request budget."""

from typing import Any, Dict

from historical_importer import HistoricalImporter
from statistics_collector import StatisticsCollector
from data_manager import get_historical_matches
from dataset_builder import build_historical_dataset


MAX_API_REQUESTS = 200
MAX_INSPECT_FIXTURES = 60

COMPLETED_STATUSES = {
    "finished", "complete", "completed", "ft", "full time",
    "full_time", "match finished", "ended", "after extra time",
    "aet", "penalties", "pen",
}

TARGET_FIELDS = [
    f"{metric}_{period}_{side}"
    for metric in ("corners", "yellow_cards")
    for period in ("full", "first_half")
    for side in ("total", "home", "away")
]


def _is_completed(match: Dict[str, Any]) -> bool:
    return (
        str(match.get("status") or "").strip().lower()
        in COMPLETED_STATUSES
    )


def _date_in_range(match_date, date_from, date_to) -> bool:
    if not match_date:
        return False

    day = str(match_date)[:10]
    return date_from <= day <= date_to


def _market_counts(matches, dataset_by_id):
    counts = {field: 0 for field in TARGET_FIELDS}

    for match in matches:
        fixture_id = str(match["fixture_id"])
        row = dataset_by_id.get(fixture_id)

        if not row:
            continue

        for field in TARGET_FIELDS:
            if row.get(field) is not None:
                counts[field] += 1

    return counts


def _all_targets_reached(counts, target_per_market):
    return all(
        counts[field] >= target_per_market
        for field in TARGET_FIELDS
    )


def _refresh_dataset(eligible):
    dataset = build_historical_dataset()

    dataset_by_id = {
        str(row["fixture_id"]): row
        for row in dataset
    }

    return _market_counts(eligible, dataset_by_id), dataset_by_id


def sync_historical_data(
    api_client,
    date_from: str,
    date_to: str,
    page_size: int = 100,
    max_pages: int = 6,
    target_per_market: int = 150,
    max_inspect_fixtures: int = 60,
) -> Dict[str, Any]:

    # Clamp caller-provided values. The app cannot override
    # either of these safety limits.
    max_inspect_fixtures = min(
        max_inspect_fixtures,
        MAX_INSPECT_FIXTURES,
    )

    max_pages = min(max_pages, 6)

    report = {
        "success": False,
        "target_reached": False,
        "date_from": date_from,
        "date_to": date_to,
        "import_report": None,
        "fixtures_found": 0,
        "fixtures_inspected": 0,
        "fixtures_processed": 0,
        "fixtures_skipped": 0,
        "target_per_market": target_per_market,
        "max_api_requests": MAX_API_REQUESTS,
        "requests_used": 0,
        "requests_remaining": MAX_API_REQUESTS,
        "budget_exhausted": False,
        "market_counts": {},
        "errors": [],
    }

    if not date_from or not date_to or date_from > date_to:
        report["errors"].append(
            "Please provide a valid date range."
        )
        return report

    if min(
        page_size,
        max_pages,
        target_per_market,
        max_inspect_fixtures,
    ) < 1:
        report["errors"].append(
            "All limits must be positive."
        )
        return report

    # Activate the hard budget before the FIRST API request.
    api_client.set_request_budget(MAX_API_REQUESTS)

    def update_budget_report():
        usage = api_client.get_request_usage()

        report["requests_used"] = usage["requests_used"]
        report["requests_remaining"] = usage["requests_remaining"]

        report["budget_exhausted"] = (
            usage["requests_remaining"] == 0
        )

    # Import fixtures within the same request budget.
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

    update_budget_report()

    stored_matches = get_historical_matches(limit=10000)

    eligible = [
        match for match in stored_matches
        if (
            _is_completed(match)
            and _date_in_range(
                match.get("match_date"),
                date_from,
                date_to,
            )
            and match.get("fixture_id")
        )
    ]

    eligible.sort(
        key=lambda item: str(item.get("match_date") or "")
    )

    report["fixtures_found"] = len(eligible)

    counts, dataset_by_id = _refresh_dataset(eligible)

    collector = StatisticsCollector(api_client)

    for match in eligible:

        if _all_targets_reached(counts, target_per_market):
            break

        if report["fixtures_inspected"] >= max_inspect_fixtures:
            break

        update_budget_report()

        if report["budget_exhausted"]:
            break

        fixture_id = str(match["fixture_id"])
        row = dataset_by_id.get(fixture_id, {})

        missing_any_target = any(
            row.get(field) is None
            for field in TARGET_FIELDS
        )

        if not missing_any_target:
            continue

        report["fixtures_inspected"] += 1

        try:
            collection = collector.collect_fixture(fixture_id)

            report["fixtures_processed"] += 1

            if collection.get("errors"):
                report["errors"].extend(
                    f"Fixture {fixture_id}: {error}"
                    for error in collection["errors"]
                )

            # Refresh locally saved data after each fixture.
            counts, dataset_by_id = _refresh_dataset(eligible)

        except Exception as exc:
            report["errors"].append(
                f"Fixture {fixture_id}: {exc}"
            )

        update_budget_report()

        if report["budget_exhausted"]:
            break

    update_budget_report()

    report["market_counts"] = counts
    report["target_reached"] = _all_targets_reached(
        counts,
        target_per_market,
    )

    report["fixtures_skipped"] = max(
        0,
        len(eligible) - report["fixtures_inspected"],
    )

    report["success"] = (
        not report["errors"]
        and not report["budget_exhausted"]
    )

    return report


def format_sync_report(report: Dict[str, Any]) -> str:
    lines = [
        "Historical Statistics Collection Report",
        "---------------------------------------",
        f"Date range: {report.get('date_from')} to {report.get('date_to')}",
        f"Eligible completed fixtures: {report.get('fixtures_found', 0)}",
        f"Fixtures inspected: {report.get('fixtures_inspected', 0)}",
        f"Fixtures processed: {report.get('fixtures_processed', 0)}",
        f"Fixtures not inspected: {report.get('fixtures_skipped', 0)}",
        f"Target per market: {report.get('target_per_market', 0)}",
        f"All market targets reached: {report.get('target_reached', False)}",
        "",
        "API request budget:",
        f"  Maximum requests: {report.get('max_api_requests', MAX_API_REQUESTS)}",
        f"  Requests used: {report.get('requests_used', 0)}",
        f"  Requests remaining: {report.get('requests_remaining', MAX_API_REQUESTS)}",
        f"  Budget exhausted: {report.get('budget_exhausted', False)}",
        "",
        "Usable records by market:",
    ]

    for field in TARGET_FIELDS:
        count = report.get("market_counts", {}).get(field, 0)
        target = report.get("target_per_market", 0)
        lines.append(f"  {field}: {count}/{target}")

    imported = report.get("import_report") or {}

    lines.extend([
        "",
        "Fixture import:",
        f"  Pages requested: {imported.get('pages_requested', 0)}",
        f"  Records received: {imported.get('records_received', 0)}",
        f"  Matches saved: {imported.get('matches_saved', 0)}",
        f"Sync completed without errors: {report.get('success', False)}",
    ])

    if report.get("errors"):
        lines.extend(["", "Errors:"])
        lines.extend(f"- {error}" for error in report["errors"])

    return "\n".join(lines)
