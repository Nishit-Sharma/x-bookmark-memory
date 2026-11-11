"""Persist source layout and generate shell launchers before any app import."""

from __future__ import annotations

import json
import os
import shlex
import sys
from pathlib import Path


def source_runtime_path(
    app_runtime: Path | None = None, *, environment: bool = True
) -> Path | None:
    if environment and (explicit := os.getenv("XBOOKMARK_TWEETXVAULT_SOURCE_RUNTIME")):
        return Path(explicit).expanduser().resolve()
    app = app_runtime or Path(sys.prefix)
    mapping = app / "xbookmark-source.json"
    if mapping.is_file():
        layout = json.loads(mapping.read_text())
        if layout.get("format") != 1 or not isinstance(layout.get("source_runtime"), str):
            raise RuntimeError("invalid staged source layout")
        source = Path(layout["source_runtime"])
        if not source.is_absolute():
            raise RuntimeError("staged source runtime must be absolute")
        return source
    sibling = app.parent / "source-runtime"
    return sibling if (sibling / "source-runtime.json").is_file() else None


def write_layout(app_runtime: Path, source_runtime: Path) -> None:
    app, source = app_runtime.resolve(), source_runtime.resolve()
    package = (
        app
        / "lib"
        / f"python{sys.version_info.major}.{sys.version_info.minor}"
        / "site-packages/xbookmark"
    )
    mapping = app / "xbookmark-source.json"
    targets = [app / "bin/tweetxvault-guarded", app / "bin/tweetxvault-guarded-helium"]
    if mapping.exists() or any(p.exists() or p.is_symlink() for p in targets):
        raise RuntimeError("refusing existing source layout or launcher")
    if not (source / "source-runtime.json").is_file() or not all(
        (package / name).is_file()
        for name in ("source_runtime.py", "source-base-lock.txt", "helium.py")
    ):
        raise RuntimeError("staged source runtime or bootstrap is missing")
    mapping.write_text(json.dumps({"format": 1, "source_runtime": str(source)}) + "\n")
    for target, helium in zip(targets, (False, True), strict=True):
        argv = [
            str(source / "bin/python"),
            "-I",
            "-S",
            "-B",
            str(package / "source_runtime.py"),
            str(source),
            str(package / "source-base-lock.txt"),
        ]
        if helium:
            argv.append("--helium")
        target.write_text("#!/bin/sh\nexec " + shlex.join(argv) + ' "$@"\n')
        target.chmod(0o755)


if __name__ == "__main__":
    write_layout(Path(sys.argv[1]), Path(sys.argv[2]))
