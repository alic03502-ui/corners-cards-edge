
"""Automatically retrieve recent team results and their match statistics."""

from datetime import datetime

from data_manager import save_match
from statistics_collector import StatisticsCollector


MAX_REQUESTS = 200
DEFAULT_MATCHES_PER_TEAM = 10


def _first(data, *keys):
    if not isinstance(data, dict):
        return None

    for key in keys:
        value = data.get(key)
        if value is not None and value != "":
            return value

    return None


def _team_object(value):
    if isinstance(value, dict):
        return value

    return {}


def _team_id(value):
    team = _team_object(value)
    result = _first(team, "id", "teamId", "team_id", "apiId")
    return str(result) if result is not None else None


def _team_name(value):
    if isinstance(value, dict):
        return (
            _first(value, "name", "teamName", "shortName", "title")
            or "Unknown"
        )

    return str(value) if value else "Unknown"


def _date(value):
    if not value:
        return None

    text = str(value).strip()

    try:
        return datetime.fromisoformat(
            text.replace("Z", "+00:00")
        ).date().isoformat()
    except ValueError:
        try:
            return datetime.strptime(text[:10], "%Y-%m-%d").date().isoformat()
        except ValueError:
            return None


def _extract_results(payload):
    """Accept documented list envelopes and common nested result shapes."""

    if isinstance(payload, list):
        return payload

    if not isinstance(payload, dict):
        return []

    data = payload.get("data")

    if isinstance(data, list):
        return data

    if isinstance(data, dict):
        for key in ("results", "fixtures", "matches", "items"):
            if isinstance(data.get(key), list):
                return data[key]

        # Some single-resource envelopes put the result object in data.
        if _first(data, "id", "fixtureId", "matchId"):
            return [data]

    for key in ("results", "fixtures", "matches", "items"):
        if isinstance(payload.get(key), list):
            return payload[key]

    return []


def _fixture_id(match):
    value = _first(match, "id", "fixtureId", "matchId")
    return str(value) if value is not None else None


def _match_team(match, side):
    keys = (
        ("homeTeam", "home_team", "homeTeamName", "home")
        if side == "home"
        else ("awayTeam", "away_team", "awayTeamName", "away")
    )

    return _first(match, *keys)


def _is_target_team(match, target_id, target_name):
    """Identify which side of a result belongs to the requested team."""

    target_name = target_name.strip().casefold()

    for side in ("home", "away"):
        value = _match_team(match, side)
        team_id = _team_id(value)

        if team_id and team_id == target_id:
            return side

        if _team_name(value).strip().casefold() == target_name:
            return side

    return None


def _save_result(match, target_side, canonical_target_name):
    fixture_id = _fixture_id(match)

    if not fixture_id:
        return None

    home_value = _match_team(match, "home")
    away_value = _match_team(match, "away")

    home_name = _team_name(home_value)
    away_name = _team_name(away_value)

    # Save the selected fixture's exact team name for the requested
    # team's side. This prevents "Espanyol" / "RCD Espanyol" mismatches.
    if target_side == "home":
        home_name = canonical_target_name
    else:
        away_name = canonical_target_name

    kickoff = _first(
        match,
        "kickoffUtc",
        "matchDate",
        "date",
        "fixtureDate",
    )

    match_date = _date(kickoff)

    if not match_date:
        return None

    league_value = _first(
        match,
        "leagueName",
        "league",
        "competition",
    )

    league_name = _team_name(league_value)

    status = _first(
        match,
        "matchStatus",
        "status",
    ) or "finished"

    save_match(
        fixture_id=fixture_id,
        match_date=match_date,
        league=league_name,
        home_team=home_name,
        away_team=away_name,
        status=str(status),
        raw_data=match,
    )

    return fixture_id


def fetch_and_store_team_history(
    api_client,
    selected_fixture,
    target_date,
    matches_per_team=DEFAULT_MATCHES_PER_TEAM,
    request_budget=MAX_REQUESTS,
):
    """
    Fetch recent completed results for both teams, store their matches,
    collect match statistics, and return a transparent report.

    All API requests share one hard request budget.
    """

    raw_fixture = selected_fixture.get("raw", {})

    home_value = _match_team(raw_fixture, "home")
    away_value = _match_team(raw_fixture, "away")

    home_id = _team_id(home_value)
    away_id = _team_id(away_value)

    home_name = selected_fixture.get("home_team") or _team_name(home_value)
    away_name = selected_fixture.get("away_team") or _team_name(away_value)

    if not home_id or not away_id:
        raise ValueError(
            "The selected fixture does not contain both team IDs. "
            "Cannot safely request team history. "
            "Expected homeTeam.id and awayTeam.id (or equivalent ID fields)."
        )

    target_date = _date(target_date)

    if not target_date:
        raise ValueError("The selected fixture date is invalid.")

    matches_per_team = max(1, min(int(matches_per_team), 10))

    api_client.set_request_budget(request_budget)

    report = {
        "home_team": home_name,
        "away_team": away_name,
        "matches_requested_per_team": matches_per_team,
        "results_received": 0,
        "matches_saved": 0,
        "statistics_attempted": 0,
        "statistics_with_data": 0,
        "errors": [],
        "requests_used": 0,
        "requests_remaining": request_budget,
    }

    # Each result is stored once even if it involves both selected teams.
    selected_matches = {}

    teams = [
        (home_id, home_name),
        (away_id, away_name),
    ]

    for team_id, team_name in teams:

        if api_client.get_request_usage()["requests_remaining"] <= 0:
            report["errors"].append(
                "Request budget exhausted before both team histories "
                "could be retrieved."
            )
            break

        try:
            payload = api_client.get(
                f"/teams/{team_id}/results",
                params={
                    "limit": matches_per_team,
                    "offset": 0,
                },
            )

            results = _extract_results(payload)

            # Keep only completed results before the selected fixture date.
            valid_results = []

            for match in results:

                if not isinstance(match, dict):
                    continue

                match_date = _date(
                    _first(
                        match,
                        "kickoffUtc",
                        "matchDate",
                        "date",
                        "fixtureDate",
                    )
                )

                if not match_date or match_date >= target_date:
                    continue

                target_side = _is_target_team(
                    match,
                    team_id,
                    team_name,
                )

                if target_side is None:
                    continue

                fixture_id = _fixture_id(match)

                if not fixture_id:
                    continue

                valid_results.append(
                    (match_date, fixture_id, match, target_side)
                )

            valid_results.sort(
                key=lambda item: item[0],
                reverse=True,
            )

            for match_date, fixture_id, match, target_side in (
                valid_results[:matches_per_team]
            ):

                if fixture_id not in selected_matches:
                    selected_matches[fixture_id] = {
                        "match": match,
                        "date": match_date,
                        "target_side": target_side,
                        "target_name": team_name,
                    }

        except Exception as error:
            report["errors"].append(
                f"Could not retrieve results for {team_name}: {error}"
            )

    report["results_received"] = len(selected_matches)

    # Save match records before collecting their statistics.
    for fixture_id, item in selected_matches.items():

        try:
            saved_id = _save_result(
                item["match"],
                item["target_side"],
                item["target_name"],
            )

            if saved_id:
                report["matches_saved"] += 1

        except Exception as error:
            report["errors"].append(
                f"Could not save match {fixture_id}: {error}"
            )

    # Fetch full-match and first-half statistics for every unique result.
    # Force refresh prevents an old empty API response from being reused.
    collector = StatisticsCollector(api_client)

    for fixture_id in selected_matches:

        if api_client.get_request_usage()["requests_remaining"] <= 0:
            report["errors"].append(
                "Request budget exhausted while collecting match statistics."
            )
            break

        report["statistics_attempted"] += 1

        try:
            result = collector.collect_fixture(
                fixture_id,
                force_refresh=True,
            )

            has_any_data = False

            for period_result in result.get("periods", {}).values():

                if (
                    period_result.get("corners_saved")
                    or period_result.get("yellow_cards_saved")
                ):
                    has_any_data = True

            if has_any_data:
                report["statistics_with_data"] += 1

            for error in result.get("errors", []):
                report["errors"].append(
                    f"Statistics for {fixture_id}: {error}"
                )

        except Exception as error:
            report["errors"].append(
                f"Statistics collection for {fixture_id}: {error}"
            )

    usage = api_client.get_request_usage()

    report["requests_used"] = usage["requests_used"]
    report["requests_remaining"] = usage["requests_remaining"]

    return report
