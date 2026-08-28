from pathlib import Path

import httpx
import pytest

from xbookmark.config import Settings
from xbookmark.enrich.ocr import OCRProcessor
from xbookmark.enrich.transcript import FasterWhisperTranscriber
from xbookmark.enrich.vision import (
    OpenAIVisionProvider,
    VisionProcessor,
    build_vision_processor,
)
from xbookmark.index.embeddings import OptionalFeatureUnavailable
from xbookmark.media.ffmpeg import FFmpegAudioExtractor


def test_ocr_reports_missing_tesseract(tmp_path: Path, monkeypatch) -> None:
    image = tmp_path / "image.png"
    image.write_bytes(b"not read because binary check fails")
    monkeypatch.setattr("xbookmark.enrich.ocr.shutil.which", lambda _name: None)

    with pytest.raises(OptionalFeatureUnavailable, match="OCR"):
        OCRProcessor().process(image)


def test_transcription_reports_missing_faster_whisper(tmp_path: Path) -> None:
    audio = tmp_path / "audio.wav"
    audio.write_bytes(b"fixture")

    with pytest.raises(OptionalFeatureUnavailable, match="transcription"):
        FasterWhisperTranscriber().transcribe_audio(audio)


def test_vision_requires_explicit_opt_in(tmp_path: Path) -> None:
    image = tmp_path / "image.png"
    image.write_bytes(b"image")

    class FakeProvider:
        name = "fake"
        model = "fake-model"

        def describe(self, _path: Path) -> str:
            raise AssertionError("provider should not be called")

    with pytest.raises(PermissionError, match="explicitly enabled"):
        VisionProcessor(FakeProvider(), allowed=False).process(image, sha256="a" * 64)


def test_openai_vision_provider_uses_responses_api_and_parses_output(tmp_path: Path) -> None:
    image = tmp_path / "image.png"
    image.write_bytes(b"fake-png")

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/responses"
        assert request.headers["authorization"] == "Bearer secret"
        body = request.content.decode()
        assert '"type":"input_image"' in body
        assert "data:image/png;base64," in body
        return httpx.Response(
            200,
            json={
                "output": [
                    {
                        "type": "message",
                        "content": [{"type": "output_text", "text": "A system diagram."}],
                    }
                ]
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler), base_url="https://api.openai.com")
    provider = OpenAIVisionProvider("secret", "gpt-5.6-luna", client=client)

    assert provider.describe(image) == "A system diagram."


def test_ffmpeg_extractor_reports_missing_binary(tmp_path: Path, monkeypatch) -> None:
    source = tmp_path / "video.mp4"
    source.write_bytes(b"fixture")
    monkeypatch.setattr("xbookmark.media.ffmpeg.shutil.which", lambda _name: None)

    with pytest.raises(OptionalFeatureUnavailable, match="audio extraction"):
        FFmpegAudioExtractor().extract(source, tmp_path / "audio.wav")


def test_ffmpeg_extractor_has_a_process_timeout(tmp_path: Path, monkeypatch) -> None:
    source = tmp_path / "video.mp4"
    source.write_bytes(b"fixture")
    calls: list[float] = []
    monkeypatch.setattr("xbookmark.media.ffmpeg.shutil.which", lambda _name: "/bin/ffmpeg")

    def fake_run(*_args, timeout, **_kwargs):
        calls.append(timeout)

    monkeypatch.setattr("xbookmark.media.ffmpeg.subprocess.run", fake_run)

    FFmpegAudioExtractor(timeout_seconds=12).extract(source, tmp_path / "audio.wav")

    assert calls == [12]


def test_vision_factory_is_off_by_default(monkeypatch) -> None:
    monkeypatch.delenv("XBOOKMARK_VISION_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    assert build_vision_processor(Settings(allow_external_vision=False)) is None


def test_vision_factory_requires_key_when_enabled(monkeypatch) -> None:
    monkeypatch.delenv("XBOOKMARK_VISION_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    settings = Settings(
        allow_external_vision=True,
        vision_provider="openai",
        vision_model="gpt-5.6-luna",
    )

    with pytest.raises(ValueError, match="API key"):
        build_vision_processor(settings)
