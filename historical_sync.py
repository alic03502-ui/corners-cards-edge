
"""Collect missing corners and card statistics for today's teams."""

from datetime import date

from data_manager import (
    get_connection,
    get_database_summary,
    get_match_statistics,
)
from dataset_builder import get_dataset_summary
from statistics_collector import StatisticsCollector


MAX_API_REQUESTS = 200
MAX_STATS_FIXTURES = 60
DEFAULT_MATCHES_PER_TEAM = 8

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

REQUIRED_DATA = {
    ("corners", "full"),
    ("corners", "first_half"),
    ("yellow_cards", "full"),
    ("yellow_cards", "first_half"),
}


def _team_name(value):
    """Normalize a team name from a string or API team object."""

    if isinstance(value, dict):
        value = (
            value.get("name")
            or value.get("teamName")
            or value.get("shortName")
            or value.get("title")
        )

    if value is None:
        return ""

    return str(value).strip()


def _team_key(value):
    return " ".join(_team_name(value).casefold().split())


def _fixture_teams(fixtures):
    """Extract unique team names from the loaded fixture list."""

    teams = {}

    for fixture in fixtures or []:
        if not isinstance(fixture, dict):
            continue

        home = _team_name(
            fixture.get("home_team")
            or fixture.get("homeTeam")
            or fixture.get("homeTeamName")
            or fixture.get("home")
        )

        away = _team_name(
            fixture.get("away_team")
            or fixture.get("awayTeam")
            or fixture.get("awayTeamName")
            or fixture.get("away")
        )

        for team in (home, away):
            key = _team_key(team)

            if key and key != "unknown":
                teams[key] = team

    return teams


def _is_completed(status):
    value = str(status or "").strip().casefold()
    return value in COMPLETED_STATUSES


def _get_previous_matches(teams, target_date, matches_per_team):
    """Find the latest completed stored matches for each requested team.

    A match is included only if its date is strictly before target_date.
    The union prevents a match involving two target teams being counted twice.
    """

    if not teams:
        return {}

    with get_connection() as connection:
        rows = connection.execute("""
            SELECT
                fixture_id,
                match_date,
                home_team,
                away_team,
                status
            FROM historical_matches
            WHERE match_date < ?
            ORDER BY match_date DESC
        """, (target_date,)).fetchall()

    matches_by_id = {}

    for team_key in teams:
        team_matches = []

        for row in rows:
            match = dict(row)

            if not _is_completed(match.get("status")):
                continue

            home_key = _team_key(match.get("home_team"))
            away_key = _team_key(match.get("away_team"))

            if team_key not in {home_key, away_key}:
                continue

            team_matches.append(match)

            if len(team_matches) >= matches_per_team:
                break

        for match in team_matches:
            fixture_id = str(match["fixture_id"])
            matches_by_id[fixture_id] = match

    return matches_by_id


def _complete_data_periods(fixture_id):
    """Return all metric/period combinations with complete stored values."""

    complete = set()

    for row in get_match_statistics(str(fixture_id)):
        metric = (
            str(row.get("metric_name") or "")
            .strip()
            .casefold()
            .replace(" ", "_")
        )

        period = str(row.get("period") or "").strip().casefold()

        if (
            (metric, period) in REQUIRED_DATA
            and row.get("home_value") is not None
            and row.get("away_value") is not None
        ):
            complete.add((metric, period))

    return complete


def _missing_data_count(fixture_id):
    return len(REQUIRED_DATA - _complete_data_periods(fixture_id))


def sync_todays_fixture_history(
    api_client,
    fixtures=None,
    matches_per_team=DEFAULT_MATCHES_PER_TEAM,
    max_inspect_fixtures=MAX_STATS_FIXTURES,
    date_from=None,
    date_to=None,
):
    """Collect missing statistics for previous matches of today's teams.

    This function deliberately does not download a broad historical results
    date range. It uses matches already stored in the local database.
    """

    target_date = date_to or date.today().isoformat()

    matches_per_team = max(1, int(matches_per_team))

    max_stats = max(
        1,
        min(int(max_inspect_fixtures), MAX_STATS_FIXTURES),
    )

    report = {
        "success": False,
        "date_from": None,
        "date_to": target_date,
        "teams_found": 0,
        "teams": [],
        "matches_imported": 0,
        "matches_skipped": 0,
        "statistics_candidates": 0,
        "statistics_fixtures_inspected": 0,
        "statistics_fixtures_processed": 0,
        "statistics_fixtures_skipped": 0,
        "corners_saved_this_run": 0,
        "yellow_cards_saved_this_run": 0,
        "full_periods_processed": 0,
        "first_half_periods_processed": 0,
        "requests_used": 0,
        "requests_remaining": MAX_API_REQUESTS,
        "market_counts": {},
        "errors": [],
    }

    api_client.set_request_budget(MAX_API_REQUESTS)

    # 1. Identify teams playing in the currently loaded fixture list.
    teams = _fixture_teams(fixtures)

    report["teams_found"] = len(teams)
    report["teams"] = sorted(teams.values())

    if not teams:
        report["errors"].append(
            "No teams found. Fetch the fixtures for the target date "
            "in the Fixtures tab before starting this sync."
        )

    else:
        # 2. Select previous completed matches from the local database.
        try:
            previous_matches = _get_previous_matches(
                teams,
                target_date,
                matches_per_team,
            )

            # 3. Check which selected matches still lack any of the
            # four required metric/period combinations.
            candidates = []

            for match in previous_matches.values():
                fixture_id = str(match["fixture_id"])
                missing = _missing_data_count(fixture_id)

                if missing:
                    candidates.append((
                        missing,
                        str(match.get("match_date") or ""),
                        match,
                    ))

            # Most missing data first, then most recent matches.
            candidates.sort(
                key=lambda item: (-item[0], item[1]),
                reverse=False,
            )

            # The sort above prioritizes missing count. Sort dates newest
            # first within the same missing-count group.
            candidates.sort(
                key=lambda item: (-item[0], item[1]),
            )

            report["statistics_candidates"] = len(candidates)

            selected = candidates[:max_stats]
            collector = StatisticsCollector(api_client)

            # 4. Collect statistics, reusing cached API responses.
            for _, _, match in selected:
                usage = api_client.get_request_usage()

                if usage["requests_remaining"] <= 0:
                    break

                fixture_id = str(match["fixture_id"])
                report["statistics_fixtures_inspected"] += 1

                try:
                    result = collector.collect_fixture(
                        fixture_id,
                        force_refresh=False,
                    )

                    report["statistics_fixtures_processed"] += 1

                    for period, period_result in result.get(
                        "periods", {}
                    ).items():

                        if period == "full":
                            report["full_periods_processed"] += 1
                        elif period == "first_half":
                            report["first_half_periods_processed"] += 1

                        if period_result.get("corners_saved"):
                            report["corners_saved_this_run"] += 1

                        if period_result.get("yellow_cards_saved"):
                            report["yellow_cards_saved_this_run"] += 1

                    for error in result.get("errors", []):
                        report["errors"].append(
                            f"Fixture {fixture_id}: {error}"
                        )

                except Exception as error:
                    report["errors"].append(
                        f"Fixture {fixture_id}: {error}"
                    )

            report["statistics_fixtures_skipped"] = (
                len(selected)
                - report["statistics_fixtures_inspected"]
            )

            # Include candidates beyond the safety cap in the skipped count.
            report["statistics_fixtures_skipped"] += max(
                0,
                len(candidates) - len(selected),
            )

        except Exception as error:
            report["errors"].append(
                f"Local historical data selection: {error}"
            )

    # 5. Report API usage and the complete training-data coverage.
    usage = api_client.get_request_usage()

    report["requests_used"] = usage["requests_used"]
    report["requests_remaining"] = usage["requests_remaining"]

    try:
        dataset = get_dataset_summary()

        report["dataset_matches"] = dataset["matches"]

        report["market_counts"] = {
            target: values["available"]
            for target, values in dataset["targets"].items()
        }

        report["database"] = get_database_summary()

    except Exception as error:
        report["errors"].append(
            f"Dataset summary: {error}"
        )

    report["success"] = (
        report["teams_found"] > 0
        and not report["errors"]
    )

    return report


def format_sync_report(report):
    lines = [
        "TODAY'S TEAMS — HISTORICAL STATISTICS REPORT",
        "--------------------------------------------",
        f"Target date: {report.get('date_to')}",
        f"Teams found: {report.get('teams_found', 0)}",
    ]

    teams = report.get("teams", [])

    if teams:
        lines.append("Teams: " + ", ".join(teams))

    lines.extend([
        "",
        "HISTORICAL MATCH SELECTION",
        f"Matches missing statistics: {report.get('statistics_candidates', 0)}",
        f"Fixtures inspected: {report.get('statistics_fixtures_inspected', 0)}",
        f"Fixtures processed: {report.get('statistics_fixtures_processed', 0)}",
        f"Fixtures skipped: {report.get('statistics_fixtures_skipped', 0)}",
        "",
        "STATISTICS SAVED THIS RUN",
        f"Periods processed — full match: {report.get('full_periods_processed', 0)}",
        f"Periods processed — first half: {report.get('first_half_periods_processed', 0)}",
        f"Corners periods saved: {report.get('corners_saved_this_run', 0)}",
        f"Yellow-card periods saved: {report.get('yellow_cards_saved_this_run', 0)}",
        "",
        "API REQUESTS",
        f"Requests used: {report.get('requests_used', 0)}",
        f"Requests remaining: {report.get('requests_remaining', 0)}",
        "",
        f"Matches in training dataset: {report.get('dataset_matches', 0)}",
        "",
        "AVAILABLE TRAINING RECORDS",
    ])

    for target, count in report.get("market_counts", {}).items():
        lines.append(f"{target}: {count}")

    lines.append(
        f"\nSync successful: {report.get('success', False)}"
    )

    if report.get("errors"):
        lines.append("\nERRORS:")
        lines.extend(
            f"- {error}" for error in report["errors"]
        )

    return "\n".join(lines)
