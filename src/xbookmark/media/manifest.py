from __future__ import annotations

import re
from pathlib import Path

_HASH_RE = re.compile(r"^[0-9a-f]{64}$")


def sanitize_extension(extension: str) -> str:
    cleaned = re.sub(r"[^a-z0-9]", "", extension.lower().lstrip("."))
    return cleaned[:12] or "bin"


def content_path(data_dir: Path, sha256: str, extension: str) -> Path:
    digest = sha256.lower()
    if not _HASH_RE.fullmatch(digest):
        raise ValueError("sha256 must be a 64-character lowercase hex digest")
    ext = sanitize_extension(extension)
    return data_dir / "media" / "sha256" / digest[:2] / digest[2:4] / f"{digest}.{ext}"
