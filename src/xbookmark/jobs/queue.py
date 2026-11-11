from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from xbookmark.db import ArchiveDB
from xbookmark.evidence import safe_error


def _now() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True)
class JobRecord:
    id: int
    operation_key: str
    kind: str
    payload: dict[str, Any]
    status: str
    retry_count: int
    error_class: str | None
    error_message: str | None
    available_at: str


class JobQueue:
    def __init__(self, db: ArchiveDB) -> None:
        self.db = db

    def enqueue(
        self,
        operation_key: str,
        kind: str,
        payload: dict[str, Any],
        *,
        retry_failed: bool = False,
        rebuild_completed: bool = False,
    ) -> bool:
        now = _now().isoformat()
        with self.db.connection:
            cursor = self.db.connection.execute(
                """
                INSERT INTO jobs
                    (operation_key, kind, payload_json, status, retry_count, available_at,
                     created_at, updated_at)
                VALUES (?, ?, ?, 'queued', 0, ?, ?, ?)
                ON CONFLICT(operation_key) DO UPDATE SET
                    status='queued', retry_count=0, available_at=excluded.available_at,
                    error_class=NULL, error_message=NULL, updated_at=excluded.updated_at
                WHERE (jobs.status='failed' AND ?) OR (jobs.status='completed' AND ?)
                """,
                (
                    operation_key,
                    kind,
                    json.dumps(payload, sort_keys=True),
                    now,
                    now,
                    now,
                    retry_failed,
                    rebuild_completed,
                ),
            )
        return cursor.rowcount == 1

    def _row(self, row: Any) -> JobRecord:
        return JobRecord(
            id=int(row["id"]),
            operation_key=str(row["operation_key"]),
            kind=str(row["kind"]),
            payload=json.loads(row["payload_json"]),
            status=str(row["status"]),
            retry_count=int(row["retry_count"]),
            error_class=row["error_class"],
            error_message=row["error_message"],
            available_at=str(row["available_at"]),
        )

    def get(self, job_id: int) -> JobRecord:
        row = self.db.connection.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        if row is None:
            raise KeyError(job_id)
        return self._row(row)

    def claim(
        self,
        *,
        limit: int,
        stale_after: timedelta = timedelta(minutes=15),
        kinds: set[str] | None = None,
        tweet_ids: list[str] | None = None,
    ) -> list[JobRecord]:
        if limit <= 0 or kinds == set():
            return []
        now = _now().isoformat()
        stale_before = (_now() - stale_after).isoformat()
        kind_filter = ""
        parameters: list[Any] = [now]
        if kinds is not None:
            placeholders = ", ".join("?" for _ in kinds)
            kind_filter = f" AND kind IN ({placeholders})"
            parameters.extend(sorted(kinds))
        if tweet_ids is not None:
            if not tweet_ids:
                return []
            placeholders = ", ".join("?" for _ in tweet_ids)
            kind_filter += f" AND json_extract(payload_json, '$.tweet_id') IN ({placeholders})"
            parameters.extend(tweet_ids)
        parameters.append(limit)
        with self.db.connection:
            self.db.connection.execute(
                "UPDATE jobs SET status='queued', available_at=?, updated_at=? "
                "WHERE status='running' AND updated_at < ?",
                (now, now, stale_before),
            )
            rows = self.db.connection.execute(
                f"""
                SELECT * FROM jobs
                WHERE status = 'queued' AND available_at <= ?
                {kind_filter}
                ORDER BY id
                LIMIT ?
                """,
                parameters,
            ).fetchall()
            ids = [int(row["id"]) for row in rows]
            self.db.connection.executemany(
                "UPDATE jobs SET status='running', updated_at=? WHERE id=? AND status='queued'",
                [(now, job_id) for job_id in ids],
            )
        return [self.get(job_id) for job_id in ids if self.get(job_id).status == "running"]

    def complete(self, job_id: int) -> None:
        with self.db.connection:
            self.db.connection.execute(
                "UPDATE jobs SET status='completed', updated_at=?, "
                "error_class=NULL, error_message=NULL WHERE id=?",
                (_now().isoformat(), job_id),
            )

    def fail(self, job_id: int, exc: Exception, *, max_retries: int = 3) -> None:
        job = self.get(job_id)
        retries = job.retry_count + 1
        if retries >= max_retries:
            status = "failed"
            available = _now()
        else:
            status = "queued"
            available = _now() + timedelta(
                seconds=getattr(exc, "retry_after", None) or min(2**retries, 60)
            )
        with self.db.connection:
            self.db.connection.execute(
                """
                UPDATE jobs
                SET status=?, retry_count=?, error_class=?, error_message=?,
                    available_at=?, updated_at=?
                WHERE id=?
                """,
                (
                    status,
                    retries,
                    type(exc).__name__,
                    safe_error(exc),
                    available.isoformat(),
                    _now().isoformat(),
                    job_id,
                ),
            )

    def retry_failed(self, tweet_ids: list[str]) -> int:
        if not tweet_ids:
            return 0
        placeholders = ", ".join("?" for _ in tweet_ids)
        with self.db.connection:
            cursor = self.db.connection.execute(
                "UPDATE jobs SET status='queued', retry_count=0, available_at=?, "
                "error_class=NULL, error_message=NULL WHERE status='failed' "
                f"AND json_extract(payload_json, '$.tweet_id') IN ({placeholders})",
                [_now().isoformat(), *tweet_ids],
            )
        return cursor.rowcount
