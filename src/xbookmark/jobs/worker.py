from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from xbookmark.jobs.queue import JobQueue

JobHandler = Callable[[dict[str, Any]], None]


@dataclass(frozen=True)
class WorkerSummary:
    claimed: int
    completed: int
    failed: int


class JobWorker:
    def __init__(
        self,
        queue: JobQueue,
        handlers: dict[str, JobHandler],
        *,
        max_retries: int = 3,
    ) -> None:
        self.queue = queue
        self.handlers = handlers
        self.max_retries = max_retries

    def run(
        self, *, limit: int, kinds: set[str] | None = None, tweet_ids: list[str] | None = None
    ) -> WorkerSummary:
        jobs = self.queue.claim(limit=limit, kinds=kinds, tweet_ids=tweet_ids)
        completed = 0
        failed = 0
        for job in jobs:
            try:
                handler = self.handlers[job.kind]
                handler(job.payload)
            except Exception as exc:
                self.queue.fail(
                    job.id,
                    exc,
                    max_retries=1
                    if isinstance(exc, (ValueError, KeyError, FileNotFoundError))
                    else self.max_retries,
                )
                failed += 1
            else:
                self.queue.complete(job.id)
                completed += 1
        return WorkerSummary(claimed=len(jobs), completed=completed, failed=failed)
