from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from xbookmark.db import ArchiveDB
from xbookmark.enrich.links import LinkExtractor
from xbookmark.enrich.threads import build_thread_document
from xbookmark.jobs.queue import JobQueue
from xbookmark.jobs.worker import JobWorker, WorkerSummary
from xbookmark.media.downloader import MediaDownloader


class EnrichmentCoordinator:
    LINK_PROCESSOR_VERSION = "link-v1"
    MEDIA_PROCESSOR_VERSION = "media-v1"
    THREAD_PROCESSOR_VERSION = "thread-v1"

    def __init__(
        self,
        db: ArchiveDB,
        data_dir: Path,
        *,
        downloader: MediaDownloader | None = None,
        link_extractor: LinkExtractor | None = None,
    ) -> None:
        self.db = db
        self.data_dir = data_dir
        self.queue = JobQueue(db)
        self.downloader = downloader or MediaDownloader(data_dir)
        self.link_extractor = link_extractor or LinkExtractor()

    @staticmethod
    def _hash(value: str) -> str:
        return hashlib.sha256(value.encode("utf-8")).hexdigest()

    def enqueue_for_bookmark(self, tweet_id: str) -> int:
        detail = self.db.get_bookmark(tweet_id)
        if detail is None:
            raise KeyError(tweet_id)
        queued = 0
        for media in self.db.list_media(tweet_id):
            if media.get("download_status") == "downloaded" and media.get("file_sha256"):
                continue
            source_key = str(media.get("local_source_path") or media["source_url"])
            key = f"media-download:{media['media_id']}:{self._hash(source_key)}:{self.MEDIA_PROCESSOR_VERSION}"
            queued += int(
                self.queue.enqueue(
                    key,
                    "media-download",
                    {"media_id": str(media["media_id"])},
                )
            )
        for link in self.db.list_links(tweet_id):
            if link.get("content_hash"):
                continue
            key = f"link-extract:{self._hash(str(link['original_url']))}:{self.LINK_PROCESSOR_VERSION}"
            queued += int(
                self.queue.enqueue(key, "link-extract", {"link_id": int(link["id"])})
            )
        conversation_id = str(detail.get("conversation_id") or tweet_id)
        thread_key = f"thread-build:{conversation_id}:{self.THREAD_PROCESSOR_VERSION}"
        queued += int(
            self.queue.enqueue(thread_key, "thread-build", {"tweet_id": tweet_id})
        )
        return queued

    def enqueue_all(self) -> int:
        return sum(self.enqueue_for_bookmark(tweet_id) for tweet_id in self.db.list_bookmark_ids())

    def _handle_media(self, payload: dict[str, Any]) -> None:
        media_id = str(payload["media_id"])
        media = self.db.get_media(media_id)
        if media is None:
            raise KeyError(media_id)
        source_path = media.get("local_source_path")
        if source_path:
            path = Path(str(source_path)).expanduser()
            asset = self.downloader.import_file(path)
        else:
            asset = self.downloader.download(str(media["source_url"]))
        self.db.store_media_asset(media_id, asset)

    def _handle_link(self, payload: dict[str, Any]) -> None:
        link_id = int(payload["link_id"])
        link = self.db.get_link(link_id)
        if link is None:
            raise KeyError(link_id)
        page = self.link_extractor.extract(str(link["original_url"]))
        self.db.store_link_extraction(link_id, page)

    def _handle_thread(self, payload: dict[str, Any]) -> None:
        build_thread_document(self.db, str(payload["tweet_id"]))

    def process(self, *, budget: int) -> WorkerSummary:
        worker = JobWorker(
            self.queue,
            {
                "media-download": self._handle_media,
                "link-extract": self._handle_link,
                "thread-build": self._handle_thread,
            },
        )
        return worker.run(limit=budget)
