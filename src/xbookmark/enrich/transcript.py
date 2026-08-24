from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from xbookmark.index.embeddings import OptionalFeatureUnavailable


@dataclass(frozen=True)
class TranscriptSegment:
    start: float
    end: float
    text: str


@dataclass(frozen=True)
class TranscriptResult:
    text: str
    segments: tuple[TranscriptSegment, ...]
    model: str
    language: str | None


class FasterWhisperTranscriber:
    def __init__(
        self,
        model: str = "small",
        *,
        device: str = "auto",
        compute_type: str = "int8",
    ) -> None:
        self.model_id = model
        self.device = device
        self.compute_type = compute_type
        self._model: Any | None = None

    def _load(self) -> Any:
        if self._model is not None:
            return self._model
        try:
            from faster_whisper import WhisperModel
        except ImportError as exc:
            raise OptionalFeatureUnavailable("transcription", extra="transcribe") from exc
        self._model = WhisperModel(
            self.model_id,
            device=self.device,
            compute_type=self.compute_type,
        )
        return self._model

    def transcribe_audio(self, path: Path) -> TranscriptResult:
        model = self._load()
        segments_iter, info = model.transcribe(str(path), vad_filter=True)
        segments = tuple(
            TranscriptSegment(
                start=float(segment.start),
                end=float(segment.end),
                text=str(segment.text).strip(),
            )
            for segment in segments_iter
        )
        text = " ".join(segment.text for segment in segments if segment.text).strip()
        return TranscriptResult(
            text=text,
            segments=segments,
            model=self.model_id,
            language=getattr(info, "language", None),
        )
