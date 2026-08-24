from pathlib import Path

from xbookmark.ingest.sync import ProcessLock, SyncAlreadyRunning


def test_process_lock_rejects_second_writer(tmp_path: Path) -> None:
    lock_path = tmp_path / "sync.lock"
    with ProcessLock(lock_path):
        try:
            with ProcessLock(lock_path):
                raise AssertionError("second lock should not be acquired")
        except SyncAlreadyRunning as exc:
            assert "already running" in str(exc)
