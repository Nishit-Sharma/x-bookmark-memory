from pathlib import Path

from xbookmark.db import ArchiveDB
from xbookmark.jobs.queue import JobQueue
from xbookmark.jobs.worker import JobWorker


def test_worker_completes_successful_job(tmp_path: Path) -> None:
    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    queue = JobQueue(db)
    queue.enqueue("ok:1", "ok", {"value": 3})
    seen: list[int] = []
    worker = JobWorker(queue, {"ok": lambda payload: seen.append(payload["value"])})

    summary = worker.run(limit=10)

    assert summary.completed == 1
    assert summary.failed == 0
    assert seen == [3]


def test_worker_records_permanent_failure(tmp_path: Path) -> None:
    db = ArchiveDB.open(tmp_path / "archive.sqlite3")
    queue = JobQueue(db)
    queue.enqueue("bad:1", "bad", {})

    def fail(_payload: dict[str, object]) -> None:
        raise ValueError("broken fixture")

    worker = JobWorker(queue, {"bad": fail}, max_retries=1)
    summary = worker.run(limit=10)

    assert summary.failed == 1
    job = queue.get(1)
    assert job.status == "failed"
    assert job.error_class == "ValueError"
