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
