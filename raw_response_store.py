
"""Store original GOAL API responses for local diagnostics and reuse."""

import json
from datetime import datetime, timezone
from typing import Any, Optional

from data_manager import get_connection, to_json


VALID_PERIODS = {"full", "first_half"}
VALID_SOURCES = {"statistics", "events", "cards"}


def _ensure_table(connection):
    connection.execute("""
        CREATE TABLE IF NOT EXISTS raw_api_responses (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            fixture_id TEXT NOT NULL,
            period TEXT NOT NULL,
            source TEXT NOT NULL,
            raw_json TEXT NOT NULL,
            captured_at TEXT NOT NULL,
            UNIQUE (fixture_id, period, source)
        )
    """)


def save_raw_api_response(
    fixture_id: str,
    period: str,
    source: str,
    raw_data: Any,
) -> None:
    if not fixture_id:
        raise ValueError("fixture_id is required.")

    if period not in VALID_PERIODS:
        raise ValueError(f"Invalid period: {period}")

    if source not in VALID_SOURCES:
        raise ValueError(f"Invalid source: {source}")

    captured_at = datetime.now(timezone.utc).isoformat()

    with get_connection() as connection:
        _ensure_table(connection)

        connection.execute("""
            INSERT INTO raw_api_responses (
                fixture_id, period, source, raw_json, captured_at
            )
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(fixture_id, period, source) DO UPDATE SET
                raw_json = excluded.raw_json,
                captured_at = excluded.captured_at
        """, (
            str(fixture_id),
            period,
            source,
            to_json(raw_data),
            captured_at,
        ))

        connection.commit()


def get_raw_api_response(
    fixture_id: str,
    period: str,
    source: str,
) -> Optional[Any]:
    """Return a previously saved response, or None if not cached."""

    if not fixture_id:
        return None

    if period not in VALID_PERIODS or source not in VALID_SOURCES:
        return None

    with get_connection() as connection:
        _ensure_table(connection)

        row = connection.execute("""
            SELECT raw_json
            FROM raw_api_responses
            WHERE fixture_id = ?
              AND period = ?
              AND source = ?
        """, (str(fixture_id), period, source)).fetchone()

    if row is None:
        return None

    try:
        return json.loads(row["raw_json"])
    except (TypeError, json.JSONDecodeError):
        return None


def get_raw_api_responses(
    fixture_id: str,
    period: Optional[str] = None,
) -> list[dict]:
    with get_connection() as connection:
        _ensure_table(connection)

        if period:
            rows = connection.execute("""
                SELECT *
                FROM raw_api_responses
                WHERE fixture_id = ? AND period = ?
                ORDER BY source
            """, (str(fixture_id), period)).fetchall()
        else:
            rows = connection.execute("""
                SELECT *
                FROM raw_api_responses
                WHERE fixture_id = ?
                ORDER BY period, source
            """, (str(fixture_id),)).fetchall()

    return [dict(row) for row in rows]
