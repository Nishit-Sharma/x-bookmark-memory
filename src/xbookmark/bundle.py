"""Write a non-secret source/skill/dependency manifest for a staged runtime."""

from __future__ import annotations

import hashlib
import json
import sys
from importlib.metadata import version
from pathlib import Path

from xbookmark.deployment import source_runtime_path


def manifest(root: Path) -> dict[str, object]:
    sources = {
        str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted((root / "src" / "xbookmark").rglob("*.py"))
    }
    source_runtime = source_runtime_path(environment=False)
    source_manifest = source_runtime / "source-runtime.json" if source_runtime else None
    source_version = (
        json.loads(source_manifest.read_text())["distributions"]["tweetxvault"]
        if source_manifest is not None and source_manifest.is_file()
        else "not_staged"
    )
    return {
        "contract": "0.2.0",
        "schema": 2,
        "sources": sources,
        "skill_sha256": hashlib.sha256(
            (root / "skills/x-bookmarks/SKILL.md").read_bytes()
        ).hexdigest(),
        "dependencies": {
            "x-bookmark-memory": version("x-bookmark-memory"),
            "tweetxvault_source": source_version,
        },
        "source_lock_sha256": hashlib.sha256(
            (root / "src/xbookmark/source-base-lock.txt").read_bytes()
        ).hexdigest(),
        "source_runtime_manifest_sha256": (
            hashlib.sha256(source_manifest.read_bytes()).hexdigest()
            if source_manifest is not None and source_manifest.is_file()
            else None
        ),
        "remote_coverage": "not_tested",
        "model_coverage": "not_tested",
    }


if __name__ == "__main__":
    Path(sys.argv[2]).write_text(json.dumps(manifest(Path(sys.argv[1])), indent=2) + "\n")
