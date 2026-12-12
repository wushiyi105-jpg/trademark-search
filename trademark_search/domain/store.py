"""SQLite persistence for review bundles."""
from __future__ import annotations

import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

DEFAULT_DB = "trademark_search.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS reviews (
    review_id TEXT PRIMARY KEY,
    case_id TEXT NOT NULL,
    input_sha256 TEXT NOT NULL,
    hard_facts_sha256 TEXT NOT NULL,
    final_output_sha256 TEXT NOT NULL,
    status TEXT NOT NULL,
    payload TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE (case_id, input_sha256)
)
"""


def db_path() -> Path:
    raw = os.environ.get("TRADEMARK_SEARCH_DB") or DEFAULT_DB
    return Path(raw)


def connect() -> sqlite3.Connection:
    path = db_path()
    if path.parent and str(path.parent) not in ("", "."):
        path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path)
    connection.execute(SCHEMA)
    return connection


def save_review(bundle: dict[str, Any]) -> None:
    """Insert, or replace the previous version of the same case+input.

    A confirmed edit produces a new review_id for the same input digest, so the row has to
    follow the newest validated payload; otherwise the edited bundle could not be read back.
    """
    with closing(connect()) as connection:
        connection.execute(
            "INSERT INTO reviews (review_id, case_id, input_sha256, hard_facts_sha256,"
            " final_output_sha256, status, payload, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)"
            " ON CONFLICT (case_id, input_sha256) DO UPDATE SET"
            " review_id = excluded.review_id,"
            " hard_facts_sha256 = excluded.hard_facts_sha256,"
            " final_output_sha256 = excluded.final_output_sha256,"
            " status = excluded.status,"
            " payload = excluded.payload,"
            " created_at = excluded.created_at",
            (
                bundle["review_id"],
                bundle["case_id"],
                bundle["input_sha256"],
                bundle["hard_facts_sha256"],
                bundle["final_output_sha256"],
                bundle["status"],
                json.dumps(bundle, ensure_ascii=False),
                bundle["created_at"],
            ),
        )
        connection.commit()


def get_review(review_id: str) -> dict[str, Any] | None:
    with closing(connect()) as connection:
        row = connection.execute(
            "SELECT payload FROM reviews WHERE review_id = ?", (review_id,)
        ).fetchone()
    if row is None:
        return None
    return json.loads(row[0])


def update_status(review_id: str, status: str, payload: dict[str, Any]) -> None:
    with closing(connect()) as connection:
        connection.execute(
            "UPDATE reviews SET status = ?, payload = ? WHERE review_id = ?",
            (status, json.dumps(payload, ensure_ascii=False), review_id),
        )
        connection.commit()


def count_reviews() -> int:
    with closing(connect()) as connection:
        row = connection.execute("SELECT COUNT(*) FROM reviews").fetchone()
    return int(row[0]) if row else 0


def list_reviews(limit: int = 50) -> list[dict[str, Any]]:
    with closing(connect()) as connection:
        rows = connection.execute(
            "SELECT payload FROM reviews ORDER BY created_at DESC LIMIT ?", (limit,)
        ).fetchall()
    return [json.loads(row[0]) for row in rows]

