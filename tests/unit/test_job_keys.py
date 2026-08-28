from datetime import UTC, datetime, timedelta
from pathlib import Path

from xbookmark.db import ArchiveDB
from xbookmark.jobs.queue import JobQueue


def test_job_operation_key_is_unique_and_claim_is_durable(tmp_path: Path) -> None:
    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    queue = JobQueue(db)

    first = queue.enqueue("ocr:abc:v1", "ocr", {"media_id": "m1"})
    duplicate = queue.enqueue("ocr:abc:v1", "ocr", {"media_id": "m1"})
    claimed = queue.claim(limit=10)

    assert first is True
    assert duplicate is False
    assert len(claimed) == 1
    assert claimed[0].operation_key == "ocr:abc:v1"
    assert claimed[0].status == "running"

    queue.complete(claimed[0].id)
    assert queue.get(claimed[0].id).status == "completed"


def test_failed_and_stale_running_jobs_can_be_recovered(tmp_path: Path) -> None:
    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    queue = JobQueue(db)
    queue.enqueue("retry:1", "ocr", {"media_id": "m1"})
    failed = queue.claim(limit=1)[0]
    queue.fail(failed.id, ValueError("bad"), max_retries=1)

    assert queue.enqueue("retry:1", "ocr", {"media_id": "m1"}) is True
    running = queue.claim(limit=1)[0]
    stale = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
    db.connection.execute("UPDATE jobs SET updated_at=? WHERE id=?", (stale, running.id))

    reclaimed = queue.claim(limit=1, stale_after=timedelta(minutes=5))

    assert [job.id for job in reclaimed] == [running.id]
