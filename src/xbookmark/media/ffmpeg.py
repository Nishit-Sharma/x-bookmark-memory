from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from xbookmark.index.embeddings import OptionalFeatureUnavailable


class FFmpegAudioExtractor:
    def extract(self, source: Path, destination: Path) -> Path:
        executable = shutil.which("ffmpeg")
        if executable is None:
            raise OptionalFeatureUnavailable("audio extraction", extra="transcribe")
        destination.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            [
                executable,
                "-nostdin",
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-i",
                str(source),
                "-vn",
                "-ac",
                "1",
                "-ar",
                "16000",
                "-c:a",
                "pcm_s16le",
                str(destination),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )
        return destination
