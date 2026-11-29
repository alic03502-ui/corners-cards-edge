
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from api_client import GoalAPIError
from data_manager import initialize_database, save_match


def extract_records(payload: Any) -> List[Dict[str, Any]]:
    """
    Extract fixture/result records from common API response structures.

    This is deliberately defensive because the exact GOAL API response
    structure still needs to be verified.
    """
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]

    if not isinstance(payload, dict):
        return []

    possible_paths = [
        payload.get("data"),
        payload.get("results"),
        payload.get("fixtures"),
        payload.get("matches"),
    ]

    data = payload.get("data")

    if isinstance(data, dict):
        possible_paths.extend([
            data.get("results"),
            data.get("fixtures"),
            data.get("matches"),
            data.get("items"),
        ])

    for candidate in possible_paths:
        if isinstance(candidate, list):
            return [
                item for item in candidate
                if isinstance(item, dict)
            ]

    return []


def first_available(record: Dict[str, Any], keys: List[str]) -> Any:
    """Return the first non-empty value found among possible field names."""
    for key in keys:
        value = record.get(key)

        if value is not None and value != "":
            return value

    return None


def normalize_fixture(record: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """
    Convert a result record into the internal match format.

    Unknown fields are not guessed. The original record is preserved
    separately as raw_json when saved.
    """
    fixture_id = first_available(
        record,
        ["fixtureId", "fixture_id", "id", "matchId", "match_id"]
    )

    if fixture_id is None:
        return None

    home_team = first_available(
        record,
        ["homeTeam", "home_team", "home", "teamHome"]
    )

    away_team = first_available(
        record,
        ["awayTeam", "away_team", "away", "teamAway"]
    )

    match_date = first_available(
        record,
        ["date", "matchDate", "match_date", "fixtureDate", "startTime"]
    )

    league = first_available(
        record,
        ["leagueName", "league_name", "league"]
    )

    season = first_available(
        record,
        ["season", "seasonName", "season_name"]
    )

    status = first_available(
        record,
        ["status", "matchStatus", "match_status"]
    )

    # Team fields may be strings or objects.
    if isinstance(home_team, dict):
        home_team = first_available(
            home_team,
            ["name", "teamName", "shortName"]
        )

    if isinstance(away_team, dict):
        away_team = first_available(
            away_team,
            ["name", "teamName", "shortName"]
        )

    if isinstance(league, dict):
        league = first_available(
            league,
            ["name", "leagueName"]
        )

    if isinstance(season, dict):
        season = first_available(
            season,
            ["name", "year"]
        )

    return {
        "fixture_id": str(fixture_id),
        "match_date": str(match_date) if match_date is not None else None,
        "league": str(league) if league is not None else None,
        "season": str(season) if season is not None else None,
        "home_team": str(home_team) if home_team is not None else None,
        "away_team": str(away_team) if away_team is not None else None,
        "status": str(status) if status is not None else None,
        "raw_json": record,
    }


class HistoricalImporter:
    """
    Imports historical results into the local SQLite database.

    No API calls happen when this class is imported or initialized.
    API requests happen only when run_import() is explicitly called.
    """

    def __init__(self, api_client):
        self.api = api_client
        initialize_database()

    def import_results(
        self,
        date_from: str,
        date_to: str,
        page_size: int = 100,
        max_pages: int = 20,
    ) -> Dict[str, Any]:
        """
        Import historical match results.

        Dates should use the format expected by the API.
        Pagination is sequential and stops when a page is empty,
        an error occurs, or max_pages is reached.
        """
        report = {
            "success": False,
            "date_from": date_from,
            "date_to": date_to,
            "pages_requested": 0,
            "records_received": 0,
            "matches_saved": 0,
            "records_skipped": 0,
            "errors": [],
        }

        if not date_from or not date_to:
            report["errors"].append("Both date_from and date_to are required.")
            return report

        if page_size < 1 or max_pages < 1:
            report["errors"].append(
                "page_size and max_pages must be positive numbers."
            )
            return report

        for page in range(max_pages):
            offset = page * page_size

            try:
                payload = self.api.get_results(
                    date_from=date_from,
                    date_to=date_to,
                    limit=page_size,
                    offset=offset,
                )

                report["pages_requested"] += 1

            except GoalAPIError as exc:
                report["errors"].append(
                    f"API error on page {page + 1}: {exc}"
                )
                break

            except Exception as exc:
                report["errors"].append(
                    f"Unexpected error on page {page + 1}: {exc}"
                )
                break

            records = extract_records(payload)
            report["records_received"] += len(records)

            if not records:
                break

            for record in records:
                match = normalize_fixture(record)

                if match is None:
                    report["records_skipped"] += 1
                    continue

                # Avoid storing records without essential team/date
                # information until the actual API schema is confirmed.
                if not match["home_team"] or not match["away_team"]:
                    report["records_skipped"] += 1
                    continue

                try:
                    save_match(match)
                    report["matches_saved"] += 1

                except Exception as exc:
                    report["records_skipped"] += 1
                    report["errors"].append(
                        f"Could not save fixture {match['fixture_id']}: {exc}"
                    )

            # A short page usually indicates the last page.
            if len(records) < page_size:
                break

        report["success"] = len(report["errors"]) == 0
        return report


def format_import_report(report: Dict[str, Any]) -> str:
    """Create a readable summary for Streamlit."""
    lines = [
        "Historical Import Report",
        "------------------------",
        f"Date range: {report.get('date_from')} to {report.get('date_to')}",
        f"Pages requested: {report.get('pages_requested', 0)}",
        f"Records received: {report.get('records_received', 0)}",
        f"Matches saved: {report.get('matches_saved', 0)}",
        f"Records skipped: {report.get('records_skipped', 0)}",
        f"Successful: {report.get('success', False)}",
    ]

    errors = report.get("errors", [])

    if errors:
        lines.append("")
        lines.append("Errors:")
        for error in errors:
            lines.append(f"- {error}")

    return "\n".join(lines)
