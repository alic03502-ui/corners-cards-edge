
"""SQLite data manager for Corners & Cards Edge."""

import json
import sqlite3
from pathlib import Path
from datetime import datetime, timezone
from typing import Any, Optional


# Database location
BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
DB_PATH = DATA_DIR / "corners_cards_edge.sqlite3"


def get_connection():
    """Create a database connection and ensure the folder exists."""

    DATA_DIR.mkdir(parents=True, exist_ok=True)

    connection = sqlite3.connect(
        DB_PATH,
        timeout=30,
    )

    connection.row_factory = sqlite3.Row

    return connection


def to_json(data: Any) -> str:
    """Convert Python data into JSON safely."""

    return json.dumps(data, ensure_ascii=False, default=str)


def to_number(value: Any) -> Optional[float]:
    """Convert a valid numeric value to float.

    Missing or invalid values remain None.
    They are never converted to zero.
    """

    if value is None:
        return None

    if isinstance(value, bool):
        return None

    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def initialize_database():
    """Create all database tables if they do not exist."""

    with get_connection() as connection:

        connection.execute("""
            CREATE TABLE IF NOT EXISTS historical_matches (
                fixture_id TEXT PRIMARY KEY,
                match_date TEXT,
                league TEXT,
                season TEXT,
                home_team TEXT,
                away_team TEXT,
                status TEXT,
                raw_json TEXT,
                updated_at TEXT NOT NULL
            )
        """)

        connection.execute("""
            CREATE TABLE IF NOT EXISTS match_statistics (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                fixture_id TEXT NOT NULL,
                period TEXT NOT NULL,
                metric_name TEXT NOT NULL,
                home_value REAL,
                away_value REAL,
                raw_json TEXT,
                updated_at TEXT NOT NULL,

                UNIQUE (
                    fixture_id,
                    period,
                    metric_name
                )
            )
        """)

        connection.execute("""
            CREATE TABLE IF NOT EXISTS live_snapshots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                fixture_id TEXT NOT NULL,
                captured_at TEXT NOT NULL,
                match_minute INTEGER,
                match_period TEXT,
                raw_json TEXT NOT NULL
            )
        """)

        connection.execute("""
            CREATE INDEX IF NOT EXISTS idx_matches_date
            ON historical_matches(match_date)
        """)

        connection.execute("""
            CREATE INDEX IF NOT EXISTS idx_stats_fixture
            ON match_statistics(fixture_id)
        """)

        connection.execute("""
            CREATE INDEX IF NOT EXISTS idx_snapshots_fixture
            ON live_snapshots(fixture_id, captured_at)
        """)

        connection.commit()


def save_match(
    fixture_id: str,
    match_date: Optional[str] = None,
    league: Optional[str] = None,
    season: Optional[str] = None,
    home_team: Optional[str] = None,
    away_team: Optional[str] = None,
    status: Optional[str] = None,
    raw_data: Optional[dict] = None,
):
    """Insert or update a historical match."""

    if not fixture_id:
        raise ValueError("fixture_id is required.")

    now = datetime.now(timezone.utc).isoformat()

    with get_connection() as connection:
        connection.execute("""
            INSERT INTO historical_matches (
                fixture_id,
                match_date,
                league,
                season,
                home_team,
                away_team,
                status,
                raw_json,
                updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)

            ON CONFLICT(fixture_id) DO UPDATE SET
                match_date = COALESCE(
                    excluded.match_date,
                    historical_matches.match_date
                ),
                league = COALESCE(
                    excluded.league,
                    historical_matches.league
                ),
                season = COALESCE(
                    excluded.season,
                    historical_matches.season
                ),
                home_team = COALESCE(
                    excluded.home_team,
                    historical_matches.home_team
                ),
                away_team = COALESCE(
                    excluded.away_team,
                    historical_matches.away_team
                ),
                status = COALESCE(
                    excluded.status,
                    historical_matches.status
                ),
                raw_json = COALESCE(
                    excluded.raw_json,
                    historical_matches.raw_json
                ),
                updated_at = excluded.updated_at
        """, (
            str(fixture_id),
            match_date,
            league,
            season,
            home_team,
            away_team,
            status,
            to_json(raw_data) if raw_data is not None else None,
            now,
        ))

        connection.commit()


def save_statistics(
    fixture_id: str,
    period: str,
    statistics: list[dict],
):
    """Save normalized match statistics.

    Expected statistic format:

    [
        {
            "name": "Corners",
            "home": 5,
            "away": 3
        },
        {
            "name": "Yellow cards",
            "home": 1,
            "away": 2
        }
    ]

    Supported period labels are full, first_half and second_half.
    Values can be None when unavailable.
    """

    if not fixture_id:
        raise ValueError("fixture_id is required.")

    allowed_periods = {
        "full",
        "first_half",
        "second_half",
    }

    if period not in allowed_periods:
        raise ValueError(
            f"Invalid period: {period}"
        )

    now = datetime.now(timezone.utc).isoformat()

    with get_connection() as connection:

        for item in statistics:

            metric_name = item.get("name")

            if not metric_name:
                continue

            home_value = to_number(item.get("home"))
            away_value = to_number(item.get("away"))

            connection.execute("""
                INSERT INTO match_statistics (
                    fixture_id,
                    period,
                    metric_name,
                    home_value,
                    away_value,
                    raw_json,
                    updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?)

                ON CONFLICT(
                    fixture_id,
                    period,
                    metric_name
                ) DO UPDATE SET
                    home_value = excluded.home_value,
                    away_value = excluded.away_value,
                    raw_json = excluded.raw_json,
                    updated_at = excluded.updated_at
            """, (
                str(fixture_id),
                period,
                str(metric_name),
                home_value,
                away_value,
                to_json(item),
                now,
            ))

        connection.commit()


def save_live_snapshot(
    fixture_id: str,
    raw_data: dict,
    match_minute: Optional[int] = None,
    match_period: Optional[str] = None,
):
    """Save one live fixture snapshot."""

    if not fixture_id:
        raise ValueError("fixture_id is required.")

    captured_at = datetime.now(timezone.utc).isoformat()

    with get_connection() as connection:
        connection.execute("""
            INSERT INTO live_snapshots (
                fixture_id,
                captured_at,
                match_minute,
                match_period,
                raw_json
            )
            VALUES (?, ?, ?, ?, ?)
        """, (
            str(fixture_id),
            captured_at,
            match_minute,
            match_period,
            to_json(raw_data),
        ))

        connection.commit()


def get_historical_matches(limit: int = 500):
    """Return the most recently updated historical matches."""

    with get_connection() as connection:
        rows = connection.execute("""
            SELECT *
            FROM historical_matches
            ORDER BY match_date DESC
            LIMIT ?
        """, (limit,)).fetchall()

    return [dict(row) for row in rows]


def get_match_statistics(
    fixture_id: str,
    period: Optional[str] = None,
):
    """Return stored statistics for a fixture."""

    with get_connection() as connection:

        if period:
            rows = connection.execute("""
                SELECT *
                FROM match_statistics
                WHERE fixture_id = ?
                AND period = ?
                ORDER BY metric_name
            """, (str(fixture_id), period)).fetchall()

        else:
            rows = connection.execute("""
                SELECT *
                FROM match_statistics
                WHERE fixture_id = ?
                ORDER BY period, metric_name
            """, (str(fixture_id),)).fetchall()

    return [dict(row) for row in rows]


def get_live_snapshots(
    fixture_id: str,
    limit: int = 100,
):
    """Return recent snapshots for one live fixture."""

    with get_connection() as connection:
        rows = connection.execute("""
            SELECT *
            FROM live_snapshots
            WHERE fixture_id = ?
            ORDER BY captured_at DESC
            LIMIT ?
        """, (str(fixture_id), limit)).fetchall()

    return [dict(row) for row in rows]


def get_database_summary():
    """Return basic database record counts."""

    with get_connection() as connection:

        matches = connection.execute("""
            SELECT COUNT(*) FROM historical_matches
        """).fetchone()[0]

        statistics = connection.execute("""
            SELECT COUNT(*) FROM match_statistics
        """).fetchone()[0]

        snapshots = connection.execute("""
            SELECT COUNT(*) FROM live_snapshots
        """).fetchone()[0]

    return {
        "historical_matches": matches,
        "statistics_records": statistics,
        "live_snapshots": snapshots,
    }


# Initialize the database when this module is imported.
initialize_database()
