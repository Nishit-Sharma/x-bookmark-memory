from __future__ import annotations

import shutil
from dataclasses import dataclass
from pathlib import Path

from xbookmark.index.embeddings import OptionalFeatureUnavailable


@dataclass(frozen=True)
class OCRResult:
    text: str
    engine: str
    version: str


class OCRProcessor:
    def process(self, path: Path) -> OCRResult:
        if shutil.which("tesseract") is None:
            raise OptionalFeatureUnavailable("OCR", extra="enrich")
        try:
            import pytesseract
            from PIL import Image
        except ImportError as exc:
            raise OptionalFeatureUnavailable("OCR", extra="enrich") from exc
        with Image.open(path) as image:
            text = pytesseract.image_to_string(image).strip()
        return OCRResult(
            text=text,
            engine="tesseract",
            version=str(pytesseract.get_tesseract_version()),
        )
