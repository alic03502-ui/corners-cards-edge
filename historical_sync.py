"""Targeted historical statistics collection for today's fixtures."""

from datetime import date
from typing import Any, Dict

from statistics_collector import StatisticsCollector
from data_manager import get_historical_matches
from dataset_builder import build_historical_dataset


MAX_API_REQUESTS = 200
MAX_INSPECT_FIXTURES = 60
MATCHES_PER_TEAM = 8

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

TARGET_FIELDS = [
    f"{metric}_{period}_{side}"
    for metric in ("corners", "yellow_cards")
    for period in ("full", "first_half")
    for side in ("total", "home", "away")
]


def _normalise_team(name: Any) -> str:
    return str(name or "").strip().lower()


def _is_completed(match: Dict[str, Any]) -> bool:
    return (
        str(match.get("status") or "").strip().lower()
        in COMPLETED_STATUSES
    )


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


def _refresh_dataset():
    dataset = build_historical_dataset()

    return {
        str(row["fixture_id"]): row
        for row in dataset
    }


def _get_todays_fixtures(fixtures):
    today = date.today().isoformat()

    return [
        fixture for fixture in fixtures
        if (
            fixture.get("fixture_id")
            and str(fixture.get("kickoff") or "")[:10] == today
            and fixture.get("home_team")
            and fixture.get("away_team")
        )
    ]


def _select_previous_matches(
    fixtures,
    stored_matches,
    matches_per_team=MATCHES_PER_TEAM,
):
    """Select the latest requested completed matches for each team."""

    selected = {}

    completed = [
        match for match in stored_matches
        if (
            _is_completed(match)
            and match.get("fixture_id")
            and match.get("match_date")
            and match.get("home_team")
            and match.get("away_team")
        )
    ]

    completed.sort(
        key=lambda item: str(item.get("match_date") or ""),
        reverse=True,
    )

    for fixture in fixtures:
        kickoff_date = str(fixture.get("kickoff") or "")[:10]

        teams = [
            fixture.get("home_team"),
            fixture.get("away_team"),
        ]

        for team in teams:
            team_key = _normalise_team(team)

            team_history = [
                match for match in completed
                if (
                    team_key in {
                        _normalise_team(match.get("home_team")),
                        _normalise_team(match.get("away_team")),
                    }
                    and str(match.get("match_date") or "")[:10]
                    < kickoff_date
                )
            ]

            for match in team_history[:matches_per_team]:
                fixture_id = str(match["fixture_id"])
                selected[fixture_id] = match

    return list(selected.values())


def sync_todays_fixture_history(
    api_client,
    fixtures,
    matches_per_team: int = MATCHES_PER_TEAM,
    max_inspect_fixtures: int = MAX_INSPECT_FIXTURES,
) -> Dict[str, Any]:
    """Collect missing stats for previous matches of today's teams.

    Historical results are not imported from the API here.
    Only completed matches already stored in the local database
    are considered for statistics collection.
    """

    matches_per_team = max(1, min(int(matches_per_team), 8))
    max_inspect_fixtures = max(
        1,
        min(int(max_inspect_fixtures), MAX_INSPECT_FIXTURES),
    )

    report = {
        "success": False,
        "date": date.today().isoformat(),
        "today_fixtures_found": 0,
        "teams_found": 0,
        "matches_selected": 0,
        "fixtures_inspected": 0,
        "fixtures_processed": 0,
        "fixtures_skipped": 0,
        "matches_per_team": matches_per_team,
        "max_api_requests": MAX_API_REQUESTS,
        "requests_used": 0,
        "requests_remaining": MAX_API_REQUESTS,
        "budget_exhausted": False,
        "market_counts": {},
        "errors": [],
    }

    todays_fixtures = _get_todays_fixtures(fixtures or [])
    report["today_fixtures_found"] = len(todays_fixtures)

    if not todays_fixtures:
        report["errors"].append(
            "No today's fixtures are loaded. "
            "Fetch today's fixtures in the Fixtures tab first."
        )
        return report

    teams = set()

    for fixture in todays_fixtures:
        teams.add(_normalise_team(fixture.get("home_team")))
        teams.add(_normalise_team(fixture.get("away_team")))

    teams.discard("")
    report["teams_found"] = len(teams)

    stored_matches = get_historical_matches(limit=10000)

    selected_matches = _select_previous_matches(
        todays_fixtures,
        stored_matches,
        matches_per_team=matches_per_team,
    )

    report["matches_selected"] = len(selected_matches)

    dataset_by_id = _refresh_dataset()
    counts = _market_counts(selected_matches, dataset_by_id)

    # Enforce a maximum of 200 requests during this sync operation.
    api_client.set_request_budget(MAX_API_REQUESTS)
    collector = StatisticsCollector(api_client)

    for match in selected_matches:

        if report["fixtures_inspected"] >= max_inspect_fixtures:
            break

        fixture_id = str(match["fixture_id"])
        row = dataset_by_id.get(fixture_id, {})

        missing_any_target = any(
            row.get(field) is None
            for field in TARGET_FIELDS
        )

        # Do not request data for matches that already have all targets.
        if not missing_any_target:
            continue

        usage = api_client.get_request_usage()

        if usage["requests_remaining"] <= 0:
            report["budget_exhausted"] = True
            break

        report["fixtures_inspected"] += 1

        try:
            result = collector.collect_fixture(fixture_id)
            report["fixtures_processed"] += 1

            if result.get("errors"):
                report["errors"].extend(
                    f"Fixture {fixture_id}: {error}"
                    for error in result["errors"]
                )

            dataset_by_id = _refresh_dataset()
            counts = _market_counts(
                selected_matches,
                dataset_by_id,
            )

        except Exception as exc:
            report["errors"].append(
                f"Fixture {fixture_id}: {exc}"
            )

        usage = api_client.get_request_usage()

        if usage["requests_remaining"] <= 0:
            report["budget_exhausted"] = True
            break

    usage = api_client.get_request_usage()

    report["requests_used"] = usage["requests_used"]
    report["requests_remaining"] = usage["requests_remaining"]
    report["budget_exhausted"] = (
        usage["requests_remaining"] == 0
    )
    report["market_counts"] = counts

    report["fixtures_skipped"] = max(
        0,
        len(selected_matches) - report["fixtures_inspected"],
    )

    report["success"] = (
        not report["errors"]
        and not report["budget_exhausted"]
    )

    return report


def format_sync_report(report: Dict[str, Any]) -> str:
    lines = [
        "Today's Team History Sync Report",
        "--------------------------------",
        f"Date: {report.get('date')}",
        f"Today's fixtures found: {report.get('today_fixtures_found', 0)}",
        f"Teams found: {report.get('teams_found', 0)}",
        f"Previous matches selected: {report.get('matches_selected', 0)}",
        f"Previous matches per team: {report.get('matches_per_team', 0)}",
        f"Fixtures inspected: {report.get('fixtures_inspected', 0)}",
        f"Fixtures processed: {report.get('fixtures_processed', 0)}",
        f"Fixtures skipped: {report.get('fixtures_skipped', 0)}",
        "",
        "API request budget:",
        f"  Maximum requests: {report.get('max_api_requests', MAX_API_REQUESTS)}",
        f"  Requests used: {report.get('requests_used', 0)}",
        f"  Requests remaining: {report.get('requests_remaining', MAX_API_REQUESTS)}",
        f"  Budget exhausted: {report.get('budget_exhausted', False)}",
        "",
        "Usable records in selected history:",
    ]

    for field in TARGET_FIELDS:
        count = report.get("market_counts", {}).get(field, 0)
        lines.append(f"  {field}: {count}")

    lines.append(
        f"\nSync completed without errors: {report.get('success', False)}"
    )

    if report.get("errors"):
        lines.extend(["", "Errors:"])
        lines.extend(f"- {error}" for error in report["errors"])

    return "\n".join(lines) 
