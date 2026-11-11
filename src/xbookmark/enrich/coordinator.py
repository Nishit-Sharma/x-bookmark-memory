from __future__ import annotations

import hashlib
import os
import tempfile
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from xbookmark.config import Settings
from xbookmark.db import ArchiveDB
from xbookmark.enrich.links import ExtractedPage, LinkExtractor, RetryableExtractionError
from xbookmark.enrich.ocr import OCRProcessor, OCRResult
from xbookmark.enrich.threads import build_thread_document
from xbookmark.enrich.transcript import FasterWhisperTranscriber, TranscriptResult
from xbookmark.enrich.vision import VisionProcessor, VisionResult
from xbookmark.evidence import safe_error
from xbookmark.index.reindex import DocumentIndex, ReindexService
from xbookmark.index.visual import VisualImageRecord
from xbookmark.jobs.queue import JobQueue
from xbookmark.jobs.worker import JobWorker, WorkerSummary
from xbookmark.media import is_static_image
from xbookmark.media.downloader import MediaDownloader
from xbookmark.media.ffmpeg import FFmpegAudioExtractor
from xbookmark.provenance import canonical_json_hash


class OCRLike(Protocol):
    def process(self, path: Path) -> OCRResult: ...


class TranscriberLike(Protocol):
    def transcribe_audio(self, path: Path) -> TranscriptResult: ...


class AudioExtractorLike(Protocol):
    def extract(self, source: Path, destination: Path) -> Path: ...


class VisualIndexLike(Protocol):
    def index_images(self, images: list[VisualImageRecord]) -> int: ...

    def indexed_media_ids(self) -> set[str]: ...

    def pending_images(
        self, images: list[VisualImageRecord], budget: int
    ) -> list[VisualImageRecord]: ...

    def matching_media_ids(self, images: list[VisualImageRecord]) -> set[str]: ...


@dataclass(frozen=True)
class VisualCoverage:
    eligible: int
    downloaded: int
    indexed: int

    @property
    def complete(self) -> bool:
        return self.indexed == self.eligible


@dataclass(frozen=True)
class StaticImageProcessingSummary:
    queued: int
    claimed: int
    completed: int
    failed: int
    text_indexed: int
    coverage: VisualCoverage
    errors: tuple[str, ...] = ()


class EnrichmentCoordinator:
    LINK_PROCESSOR_VERSION = "link-v2"
    MEDIA_PROCESSOR_VERSION = "media-v2"
    THREAD_PROCESSOR_VERSION = "thread-v2"
    OCR_PROCESSOR_VERSION = "ocr-v2"
    VISION_PROCESSOR_VERSION = "vision-v2"
    TRANSCRIPT_PROCESSOR_VERSION = "transcript-v2"
    VISUAL_PROCESSOR_VERSION = "visual-v1"

    def __init__(
        self,
        db: ArchiveDB,
        data_dir: Path,
        *,
        downloader: MediaDownloader | None = None,
        link_extractor: LinkExtractor | None = None,
        ocr_processor: OCRLike | None = None,
        vision_processor: VisionProcessor | None = None,
        transcriber: TranscriberLike | None = None,
        audio_extractor: AudioExtractorLike | None = None,
        transcription_max_seconds: int = 60 * 60,
        transcription_max_bytes: int = 250 * 1024 * 1024,
    ) -> None:
        self.db = db
        self.data_dir = data_dir
        self.queue = JobQueue(db)
        self.downloader = downloader or MediaDownloader(data_dir)
        self.link_extractor = link_extractor or LinkExtractor()
        self.ocr_processor = ocr_processor or OCRProcessor()
        self.vision_processor = vision_processor
        self.transcriber = transcriber or FasterWhisperTranscriber()
        self.audio_extractor = audio_extractor or FFmpegAudioExtractor(
            max_seconds=transcription_max_seconds
        )
        self.transcription_max_seconds = transcription_max_seconds
        self.transcription_max_bytes = transcription_max_bytes

    @staticmethod
    def _hash(value: str) -> str:
        return hashlib.sha256(value.encode("utf-8")).hexdigest()

    @staticmethod
    def _is_audio_video(media_type: str) -> bool:
        return media_type.lower() in {"video", "animated_gif", "gif", "audio", "mp4", "mov", "webm"}

    def _enqueue_media_text(self, media_id: str) -> int:
        media = self.db.get_media(media_id)
        if media is None or not media.get("file_sha256") or not media.get("local_relative_path"):
            return 0
        digest = str(media["file_sha256"])
        media_type = str(media["media_type"])
        queued = 0
        if is_static_image(media_type, media.get("mime_type")):
            if not media.get("ocr_text"):
                queued += int(
                    self.queue.enqueue(
                        f"ocr:{media_id}:{digest}:{self.OCR_PROCESSOR_VERSION}",
                        "ocr",
                        {
                            "media_id": media_id,
                            "tweet_id": str(media["tweet_id"]),
                            "expected_url": media["source_url"],
                            "expected_local_path": media.get("local_source_path"),
                            "expected_sha": media.get("file_sha256"),
                        },
                    )
                )
            if self.vision_processor is not None and not media.get("vision_description"):
                queued += int(
                    self.queue.enqueue(
                        f"vision:{media_id}:{digest}:{self.VISION_PROCESSOR_VERSION}",
                        "vision",
                        {
                            "media_id": media_id,
                            "tweet_id": str(media["tweet_id"]),
                            "expected_url": media["source_url"],
                            "expected_local_path": media.get("local_source_path"),
                            "expected_sha": media.get("file_sha256"),
                        },
                    )
                )
        if self._is_audio_video(media_type) and not media.get("transcript"):
            queued += int(
                self.queue.enqueue(
                    f"transcript:{media_id}:{digest}:{self.TRANSCRIPT_PROCESSOR_VERSION}",
                    "transcript",
                    {
                        "media_id": media_id,
                        "tweet_id": str(media["tweet_id"]),
                        "expected_url": media["source_url"],
                        "expected_local_path": media.get("local_source_path"),
                        "expected_sha": media.get("file_sha256"),
                    },
                )
            )
        return queued

    def _enqueue_image_ocr(self, media_id: str) -> int:
        media = self.db.get_media(media_id)
        if (
            media is None
            or not is_static_image(str(media["media_type"]), media.get("mime_type"))
            or not media.get("file_sha256")
            or not media.get("local_relative_path")
            or media.get("ocr_text") is not None
        ):
            return 0
        return int(
            self.queue.enqueue(
                f"ocr:{media_id}:{media['file_sha256']}:{self.OCR_PROCESSOR_VERSION}",
                "ocr",
                {
                    "media_id": media_id,
                    "tweet_id": str(media["tweet_id"]),
                    "expected_url": media["source_url"],
                    "expected_local_path": media.get("local_source_path"),
                    "expected_sha": media.get("file_sha256"),
                },
            )
        )

    def _is_downloaded(self, media: dict[str, Any]) -> bool:
        if not media.get("file_sha256") or not media.get("local_relative_path"):
            return False
        try:
            return self._media_path(media).is_file()
        except (FileNotFoundError, ValueError):
            return False

    def enqueue_static_images(self) -> int:
        queued = 0
        for media in self.db.list_media():
            if not is_static_image(str(media["media_type"]), media.get("mime_type")):
                continue
            media_id = str(media["media_id"])
            if self._is_downloaded(media):
                queued += self._enqueue_image_ocr(media_id)
                continue
            source_key = str(media.get("local_source_path") or media["source_url"])
            queued += int(
                self.queue.enqueue(
                    f"static-image-download:{media_id}:{self._hash(source_key)}:"
                    f"{self.MEDIA_PROCESSOR_VERSION}",
                    "static-image-download",
                    {
                        "media_id": media_id,
                        "tweet_id": str(media["tweet_id"]),
                        "expected_url": media["source_url"],
                        "expected_local_path": media.get("local_source_path"),
                        "expected_sha": media.get("file_sha256"),
                    },
                )
            )
        return queued

    def enqueue_for_bookmark(self, tweet_id: str, *, refresh_links: bool = False) -> int:
        detail = self.db.get_bookmark(tweet_id)
        if detail is None:
            raise KeyError(tweet_id)
        queued = 0
        for media in self.db.list_media(tweet_id):
            if media.get("download_status") == "downloaded" and media.get("file_sha256"):
                queued += self._enqueue_media_text(str(media["media_id"]))
                continue
            source_key = str(media.get("local_source_path") or media["source_url"])
            key = (
                f"media-download:{media['media_id']}:{self._hash(source_key)}:"
                f"{self.MEDIA_PROCESSOR_VERSION}"
            )
            queued += int(
                self.queue.enqueue(
                    key,
                    "media-download",
                    {
                        "media_id": str(media["media_id"]),
                        "tweet_id": tweet_id,
                        "expected_url": media["source_url"],
                        "expected_local_path": media.get("local_source_path"),
                        "expected_sha": media.get("file_sha256"),
                    },
                )
            )
        for link in self.db.list_links(tweet_id):
            if (
                not refresh_links
                and link.get("content_hash")
                and link.get("evidence_status") in {"partial", "extracted"}
            ):
                continue
            key = (
                f"link-extract:{link['id']}:{self._hash(str(link['original_url']))}:"
                f"{self.LINK_PROCESSOR_VERSION}"
            )
            if refresh_links:
                key += ":refresh:" + str(uuid.uuid4())
            queued += int(
                self.queue.enqueue(
                    key,
                    "link-extract",
                    {"link_id": int(link["id"]), "tweet_id": tweet_id, "refresh": refresh_links},
                )
            )
        parents = {str(post["tweet_id"]) for post in self.db.get_thread(tweet_id)}
        parents.update(
            str(row[0])
            for row in self.db.connection.execute(
                "SELECT DISTINCT d.parent_tweet_id FROM documents d, "
                "json_each(d.provenance_json, '$.tweet_ids') member "
                "WHERE d.kind='thread' AND member.value=?",
                (tweet_id,),
            )
        )
        queued += sum(self._enqueue_thread(parent) for parent in sorted(parents))
        return queued

    def _enqueue_thread(self, tweet_id: str) -> int:
        detail = self.db.get_bookmark(tweet_id)
        if detail is None:
            return 0
        conversation_id = str(detail.get("conversation_id") or tweet_id)
        thread_hash = canonical_json_hash(self.db.get_thread(tweet_id))
        thread_key = (
            f"thread-build:{conversation_id}:{tweet_id}:{thread_hash}:"
            f"{self.THREAD_PROCESSOR_VERSION}"
        )
        current = self.db.connection.execute(
            "SELECT 1 FROM documents WHERE document_id=? AND active=1",
            (f"thread:{conversation_id}:{tweet_id}",),
        ).fetchone()
        return int(
            self.queue.enqueue(
                thread_key,
                "thread-build",
                {"tweet_id": tweet_id},
                rebuild_completed=current is None,
            )
        )

    def enqueue_all(
        self, tweet_ids: list[str] | None = None, *, refresh_links: bool = False
    ) -> int:
        ids = tweet_ids if tweet_ids is not None else self.db.list_bookmark_ids()
        return sum(
            self.enqueue_for_bookmark(tweet_id, refresh_links=refresh_links) for tweet_id in ids
        )

    def _media_path(self, media: dict[str, Any]) -> Path:
        relative = media.get("local_relative_path")
        if not relative:
            raise FileNotFoundError(f"media is not downloaded: {media['media_id']}")
        path = (self.data_dir / str(relative)).resolve()
        root = self.data_dir.resolve()
        if path != root and root not in path.parents:
            raise ValueError("media path escaped the data directory")
        return path

    def _media_input(self, payload: dict[str, Any]) -> dict[str, Any]:
        media = self.db.get_media(str(payload["media_id"]))
        if not media or not media.get("active"):
            raise ValueError("media input no longer current")
        if "expected_url" not in payload:
            raise ValueError("legacy media job needs a fresh validated operation")
        if (
            payload["expected_url"] != media["source_url"]
            or payload.get("expected_local_path") != media.get("local_source_path")
            or (payload.get("expected_sha") and payload["expected_sha"] != media.get("file_sha256"))
        ):
            raise ValueError("media job input changed")
        return media

    def _handle_media(self, payload: dict[str, Any]) -> None:
        media_id = str(payload["media_id"])
        media = self._media_input(payload)
        if media is None or not media.get("active"):
            raise ValueError("media input no longer current")
        source_path = media.get("local_source_path")
        if source_path:
            path = Path(str(source_path)).expanduser()
            asset = self.downloader.import_file(path)
        else:
            asset = self.downloader.download(str(media["source_url"]))
        self.db.store_media_asset(
            media_id,
            asset,
            expected_source_url=str(media["source_url"]),
            expected_local_source_path=media.get("local_source_path"),
            expected_file_sha256=media.get("file_sha256"),
        )
        self._enqueue_media_text(media_id)

    def _handle_static_image(self, payload: dict[str, Any]) -> None:
        media_id = str(payload["media_id"])
        media = self._media_input(payload)
        if media is None or not media.get("active"):
            raise ValueError("media input no longer current")
        if not is_static_image(str(media["media_type"]), media.get("mime_type")):
            raise ValueError(f"media is not a static image: {media_id}")
        source_path = media.get("local_source_path")
        asset = (
            self.downloader.import_file(Path(str(source_path)).expanduser())
            if source_path
            else self.downloader.download(str(media["source_url"]))
        )
        self.db.store_media_asset(
            media_id,
            asset,
            expected_source_url=str(media["source_url"]),
            expected_local_source_path=media.get("local_source_path"),
            expected_file_sha256=media.get("file_sha256"),
        )
        self._enqueue_image_ocr(media_id)

    def _handle_link(self, payload: dict[str, Any]) -> None:
        link_id = int(payload["link_id"])
        link = self.db.get_link(link_id)
        if link is None or not link.get("active"):
            raise ValueError("link input no longer current")
        cached = next(
            (
                item
                for item in self.db.list_links()
                if item["original_url"] == link["original_url"]
                and item.get("content_hash")
                and item.get("evidence_status") in {"partial", "extracted"}
            ),
            None,
        )
        if cached and not payload.get("refresh"):
            page = ExtractedPage(
                original_url=str(link["original_url"]),
                resolved_url=str(cached["resolved_url"]),
                http_status=cached["http_status"],
                content_type=cached["content_type"],
                title=cached["title"],
                author=cached["author"],
                publication_date=cached["publication_date"],
                markdown=cached["extracted_markdown"],
                text=cached["extracted_text"],
                content_hash=cached["content_hash"],
                evidence_status=cached["evidence_status"],
                fetched_at=cached["crawled_at"],
            )
        else:
            try:
                page = self.link_extractor.extract(str(link["original_url"]))
            except Exception as exc:
                import httpx

                retryable = isinstance(exc, (TimeoutError, httpx.TransportError, OSError))
                self.db.store_link_extraction(
                    link_id,
                    ExtractedPage(
                        original_url=str(link["original_url"]),
                        resolved_url=str(link["original_url"]),
                        http_status=None,
                        content_type=None,
                        title=None,
                        author=None,
                        publication_date=None,
                        markdown="",
                        text="",
                        content_hash="",
                        evidence_status="retryable" if retryable else "failed",
                    ),
                )
                raise
        self.db.store_link_extraction(link_id, page)
        if page.evidence_status == "retryable":
            raise RetryableExtractionError(page.retry_after)

    def _handle_thread(self, payload: dict[str, Any]) -> None:
        build_thread_document(self.db, str(payload["tweet_id"]))

    def _handle_ocr(self, payload: dict[str, Any]) -> None:
        media_id = str(payload["media_id"])
        media = self._media_input(payload)
        if media is None or not media.get("active"):
            raise ValueError("media input no longer current")
        result = self.ocr_processor.process(self._media_path(media))
        input_hash = str(media["file_sha256"])
        content_hash = canonical_json_hash(
            {
                "input_sha256": input_hash,
                "engine": result.engine,
                "version": result.version,
                "text": result.text,
            }
        )
        self.db.store_media_text(
            media_id,
            kind="image_ocr",
            text=result.text,
            provenance={
                "processor": result.engine,
                "version": result.version,
                "input_sha256": input_hash,
            },
            content_hash=content_hash,
        )

    def _handle_vision(self, payload: dict[str, Any]) -> None:
        if self.vision_processor is None:
            raise RuntimeError("vision job was queued without a configured vision processor")
        media_id = str(payload["media_id"])
        media = self._media_input(payload)
        if media is None or not media.get("active"):
            raise ValueError("media input no longer current")
        input_hash = str(media["file_sha256"])
        result: VisionResult = self.vision_processor.process(
            self._media_path(media), sha256=input_hash
        )
        content_hash = canonical_json_hash(
            {
                "input_sha256": input_hash,
                "provider": result.provider,
                "model": result.model,
                "text": result.text,
            }
        )
        self.db.store_media_text(
            media_id,
            kind="image_description",
            text=result.text,
            provenance={
                "provider": result.provider,
                "model": result.model,
                "input_sha256": input_hash,
                "external": True,
            },
            content_hash=content_hash,
        )

    def _handle_transcript(self, payload: dict[str, Any]) -> None:
        media_id = str(payload["media_id"])
        media = self._media_input(payload)
        if media is None or not media.get("active"):
            raise ValueError("media input no longer current")
        path = self._media_path(media)
        if path.stat().st_size > self.transcription_max_bytes:
            raise ValueError("media exceeds transcription byte limit")
        duration = media.get("duration_seconds")
        if (
            duration is None
            or float(duration) <= 0
            or float(duration) > self.transcription_max_seconds
        ):
            raise ValueError("media exceeds transcription duration limit")
        temp_dir = self.data_dir / "media" / ".tmp"
        temp_dir.mkdir(parents=True, exist_ok=True)
        fd, name = tempfile.mkstemp(prefix="audio-", suffix=".wav", dir=temp_dir)
        os.close(fd)
        audio_path = Path(name)
        try:
            self.audio_extractor.extract(path, audio_path)
            result = self.transcriber.transcribe_audio(audio_path)
        finally:
            audio_path.unlink(missing_ok=True)
        input_hash = str(media["file_sha256"])
        segments = [
            {"start": segment.start, "end": segment.end, "text": segment.text}
            for segment in result.segments
        ]
        content_hash = canonical_json_hash(
            {
                "input_sha256": input_hash,
                "model": result.model,
                "language": result.language,
                "segments": segments,
            }
        )
        self.db.store_media_text(
            media_id,
            kind="media_transcript",
            text=result.text,
            provenance={
                "processor": "faster-whisper",
                "model": result.model,
                "language": result.language,
                "segments": segments,
                "input_sha256": input_hash,
            },
            content_hash=content_hash,
        )

    def process(self, *, budget: int, tweet_ids: list[str] | None = None) -> WorkerSummary:
        worker = JobWorker(
            self.queue,
            {
                "media-download": self._handle_media,
                "link-extract": self._handle_link,
                "thread-build": self._handle_thread,
                "ocr": self._handle_ocr,
                "vision": self._handle_vision,
                "transcript": self._handle_transcript,
            },
        )
        total = WorkerSummary(claimed=0, completed=0, failed=0)
        deadline = time.monotonic() + 60
        while total.claimed < budget and time.monotonic() < deadline:
            summary = worker.run(limit=1, tweet_ids=tweet_ids)
            total = WorkerSummary(
                total.claimed + summary.claimed,
                total.completed + summary.completed,
                total.failed + summary.failed,
            )
            if summary.claimed == 0:
                break
        return total

    def process_static_images(
        self,
        *,
        budget: int,
        visual_index: VisualIndexLike,
        document_index: DocumentIndex | None = None,
    ) -> StaticImageProcessingSummary:
        queued = self.enqueue_static_images()
        worker = JobWorker(
            self.queue,
            {
                "static-image-download": self._handle_static_image,
                "ocr": self._handle_ocr,
            },
            max_retries=1,
        )
        claimed = completed = failed = 0
        while claimed < budget:
            summary = worker.run(
                limit=budget - claimed,
                kinds={"static-image-download", "ocr"},
            )
            claimed += summary.claimed
            completed += summary.completed
            failed += summary.failed
            if summary.claimed == 0:
                break

        eligible = [
            media
            for media in self.db.list_media()
            if is_static_image(str(media["media_type"]), media.get("mime_type"))
        ]
        downloaded = [media for media in eligible if self._is_downloaded(media)]
        records = [
            VisualImageRecord(
                media_id=str(media["media_id"]),
                parent_tweet_id=str(media["tweet_id"]),
                path=self._media_path(media),
                source_hash=str(media["file_sha256"]),
                processor_version=self.VISUAL_PROCESSOR_VERSION,
            )
            for media in downloaded
        ]
        errors: list[str] = []
        indexed_ids: set[str] = set()
        if records:
            try:
                visual_index.index_images(visual_index.pending_images(records, budget))
            except Exception as exc:
                errors.append(f"visual index: {safe_error(exc)}")
            try:
                indexed_ids = visual_index.matching_media_ids(records)
            except Exception as exc:
                if not errors:
                    errors.append(f"visual index: {safe_error(exc)}")

        text_indexed = 0
        if document_index is not None:
            try:
                text_indexed = ReindexService(self.db, document_index).run(max_documents=budget)
            except Exception as exc:
                errors.append(f"text index: {safe_error(exc)}")

        eligible_ids = {str(media["media_id"]) for media in eligible}
        return StaticImageProcessingSummary(
            queued=queued,
            claimed=claimed,
            completed=completed,
            failed=failed,
            text_indexed=text_indexed,
            coverage=VisualCoverage(
                eligible=len(eligible),
                downloaded=len(downloaded),
                indexed=len(eligible_ids & indexed_ids),
            ),
            errors=tuple(errors),
        )


def build_enrichment_coordinator(db: ArchiveDB, settings: Settings) -> EnrichmentCoordinator:
    from xbookmark.enrich.vision import build_vision_processor

    if not isinstance(settings, Settings):
        raise TypeError("settings must be an xbookmark.config.Settings instance")
    data_dir = db.path.parent
    return EnrichmentCoordinator(
        db,
        data_dir,
        downloader=MediaDownloader(data_dir, max_bytes=settings.media_max_bytes),
        link_extractor=LinkExtractor(
            timeout_seconds=settings.link_crawl_timeout_seconds,
            max_bytes=settings.link_max_bytes,
        ),
        vision_processor=build_vision_processor(settings),
        transcription_max_seconds=settings.transcription_max_seconds,
        transcription_max_bytes=settings.media_max_bytes,
    )
