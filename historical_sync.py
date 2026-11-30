
"""Import historical results directly from GOAL API."""

from datetime import date, timedelta

from data_manager import save_match, get_database_summary
from dataset_builder import get_dataset_summary
from statistics_collector import StatisticsCollector


MAX_API_REQUESTS = 200
PAGE_SIZE = 500
MAX_PAGES = 10
MAX_STATS_FIXTURES = 50

COMPLETED_STATUSES = {
    "finished", "complete", "completed", "ft",
    "full time", "full_time", "match finished",
    "ended", "after extra time", "aet",
    "penalties", "pen",
}


def get_value(data, *keys):
    for key in keys:
        value = data.get(key)
        if value is not None:
            return value
    return None


def get_name(value):
    if isinstance(value, dict):
        value = get_value(
            value, "name", "teamName", "shortName", "title"
        )
    return str(value).strip() if value is not None else ""


def extract_results(payload):
    if isinstance(payload, list):
        return payload

    if not isinstance(payload, dict):
        raise ValueError("Unexpected GOAL API response.")

    for key in ("data", "results", "matches", "items", "fixtures"):
        value = payload.get(key)

        if isinstance(value, list):
            return value

        if isinstance(value, dict):
            for nested in ("results", "matches", "items", "fixtures"):
                if isinstance(value.get(nested), list):
                    return value[nested]

    raise ValueError(
        "Could not find results in GOAL API response. "
        "Check the /results response structure."
    )


def normalize_result(item):
    if not isinstance(item, dict):
        return None

    fixture_id = get_value(
        item, "id", "fixtureId", "matchId", "fixture_id"
    )

    home = get_name(get_value(
        item, "homeTeam", "homeTeamName", "home_team", "home"
    ))

    away = get_name(get_value(
        item, "awayTeam", "awayTeamName", "away_team", "away"
    ))

    match_date = get_value(
        item,
        "kickoffUtc",
        "matchDate",
        "date",
        "fixtureDate",
        "kickoff",
        "match_date",
    )

    status = get_value(item, "matchStatus", "status", "state")

    league = get_name(get_value(
        item, "leagueName", "league", "competition"
    ))

    season = get_value(item, "season", "seasonName")

    if not fixture_id or not home or not away or not match_date:
        return None

    match_date = str(match_date)[:10]
    status = str(status or "").strip().lower()

    # Some API responses provide scores but no match status.
    if not status:
        score = item.get("score")

        has_score = (
            isinstance(score, dict)
            and score.get("home") is not None
            and score.get("away") is not None
        )

        if not has_score:
            has_score = (
                get_value(item, "homeScore", "homeTeamScore") is not None
                and get_value(item, "awayScore", "awayTeamScore") is not None
            )

        if has_score:
            status = "finished"

    return {
        "fixture_id": str(fixture_id),
        "match_date": match_date,
        "league": league or None,
        "season": str(season) if season is not None else None,
        "home_team": home,
        "away_team": away,
        "status": status,
        "raw_data": item,
    }


def sync_todays_fixture_history(
    api_client,
    fixtures=None,
    matches_per_team=8,
    max_inspect_fixtures=MAX_STATS_FIXTURES,
    date_from=None,
    date_to=None,
):
    """Import GOAL results and collect statistics for training."""

    end_date = date_to or date.today().isoformat()

    start_date = date_from or (
        date.today() - timedelta(days=365)
    ).isoformat()

    max_stats = max(
        1,
        min(int(max_inspect_fixtures), MAX_STATS_FIXTURES)
    )

    report = {
        "success": False,
        "date_from": start_date,
        "date_to": end_date,
        "result_pages": 0,
        "results_received": 0,
        "matches_imported": 0,
        "matches_skipped": 0,
        "statistics_fixtures_inspected": 0,
        "statistics_fixtures_processed": 0,
        "statistics_fixtures_skipped": 0,
        "requests_used": 0,
        "requests_remaining": MAX_API_REQUESTS,
        "market_counts": {},
        "errors": [],
    }

    api_client.set_request_budget(MAX_API_REQUESTS)

    imported = {}

    # STEP 1: IMPORT RESULTS DIRECTLY FROM GOAL API

    try:
        for page in range(MAX_PAGES):

            offset = page * PAGE_SIZE

            payload = api_client.get_results(
                date_from=start_date,
                date_to=end_date,
                limit=PAGE_SIZE,
                offset=offset,
            )

            results = extract_results(payload)

            report["result_pages"] += 1
            report["results_received"] += len(results)

            for item in results:

                match = normalize_result(item)

                if match is None:
                    report["matches_skipped"] += 1
                    continue

                if match["status"] not in COMPLETED_STATUSES:
                    report["matches_skipped"] += 1
                    continue

                save_match(**match)

                imported[match["fixture_id"]] = match

            if len(results) < PAGE_SIZE:
                break

    except Exception as error:
        report["errors"].append(
            f"GOAL results import: {error}"
        )

    report["matches_imported"] = len(imported)

    # STEP 2: COLLECT STATISTICS FOR IMPORTED MATCHES

    ordered_matches = sorted(
        imported.values(),
        key=lambda match: match["match_date"],
        reverse=True,
    )[:max_stats]

    collector = StatisticsCollector(api_client)

    for match in ordered_matches:

        usage = api_client.get_request_usage()

        if usage["requests_remaining"] <= 0:
            break

        report["statistics_fixtures_inspected"] += 1

        try:
            result = collector.collect_fixture(
                match["fixture_id"]
            )

            report["statistics_fixtures_processed"] += 1

            for error in result.get("errors", []):
                report["errors"].append(
                    f"Fixture {match['fixture_id']}: {error}"
                )

        except Exception as error:
            report["errors"].append(
                f"Fixture {match['fixture_id']}: {error}"
            )

    report["statistics_fixtures_skipped"] = max(
        0,
        len(ordered_matches)
        - report["statistics_fixtures_inspected"],
    )

    # STEP 3: CHECK TRAINING DATA

    usage = api_client.get_request_usage()

    report["requests_used"] = usage["requests_used"]
    report["requests_remaining"] = usage["requests_remaining"]

    dataset = get_dataset_summary()

    report["dataset_matches"] = dataset["matches"]

    report["market_counts"] = {
        target: values["available"]
        for target, values in dataset["targets"].items()
    }

    report["database"] = get_database_summary()

    report["success"] = (
        report["matches_imported"] > 0
        and not report["errors"]
    )

    if report["matches_imported"] == 0 and not report["errors"]:
        report["errors"].append(
            "No completed matches were returned by GOAL API."
        )

    return report


def format_sync_report(report):

    lines = [
        "GOAL API HISTORICAL IMPORT REPORT",
        "---------------------------------",
        f"Date range: {report.get('date_from')} to {report.get('date_to')}",
        f"Results pages fetched: {report.get('result_pages', 0)}",
        f"Results received: {report.get('results_received', 0)}",
        f"Completed matches imported: {report.get('matches_imported', 0)}",
        f"Matches skipped: {report.get('matches_skipped', 0)}",
        "",
        "STATISTICS COLLECTION",
        f"Fixtures inspected: {report.get('statistics_fixtures_inspected', 0)}",
        f"Fixtures processed: {report.get('statistics_fixtures_processed', 0)}",
        f"Fixtures skipped: {report.get('statistics_fixtures_skipped', 0)}",
        "",
        "API REQUESTS",
        f"Requests used: {report.get('requests_used', 0)}",
        f"Requests remaining: {report.get('requests_remaining', 0)}",
        "",
        f"Matches in training dataset: {report.get('dataset_matches', 0)}",
        "",
        "AVAILABLE TRAINING RECORDS",
    ]

    for target, count in report.get("market_counts", {}).items():
        lines.append(f"{target}: {count}")

    lines.append(
        f"\nImport successful: {report.get('success', False)}"
    )

    if report.get("errors"):
        lines.append("\nERRORS:")
        lines.extend(
            f"- {error}" for error in report["errors"]
        )

    return "\n".join(lines)

