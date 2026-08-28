from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sqlite3
import tarfile
import tempfile
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath

from pydantic import BaseModel, ConfigDict

from xbookmark.paths import ArchivePaths


class BackupFile(BaseModel):
    model_config = ConfigDict(frozen=True)

    path: str
    size: int
    sha256: str


class BackupManifest(BaseModel):
    model_config = ConfigDict(frozen=True)

    format_version: int = 1
    app: str = "x-bookmark-memory"
    app_version: str = "0.1.0"
    created_at: str
    files: tuple[BackupFile, ...]


def _sha256(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(1024 * 1024):
            hasher.update(chunk)
    return hasher.hexdigest()


def _redact_config(text: str) -> str:
    secret_key = re.compile(r"(?i)(token|secret|password|api[_-]?key|auth[_-]?token|ct0|cookie)")
    output: list[str] = []
    for line in text.splitlines():
        if "=" not in line:
            output.append(line)
            continue
        key, _value = line.split("=", 1)
        if secret_key.search(key):
            output.append(f'{key.rstrip()} = "REDACTED"')
        else:
            output.append(line)
    return "\n".join(output) + ("\n" if text.endswith("\n") else "")


def _assert_no_symlinks(path: Path) -> None:
    if path.is_symlink():
        raise ValueError(f"backup source contains symlink: {path}")
    if path.is_dir():
        for child in path.rglob("*"):
            if child.is_symlink():
                raise ValueError(f"backup source contains symlink: {child}")


def _copy_database(source: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    wal = source.with_name(source.name + "-wal")
    if not wal.exists():
        shutil.copy2(source, destination)
        return
    source_connection = sqlite3.connect(f"file:{source}?mode=ro", uri=True)
    destination_connection = sqlite3.connect(destination)
    try:
        source_connection.backup(destination_connection)
    finally:
        destination_connection.close()
        source_connection.close()


def _stage_backup(paths: ArchivePaths, staging: Path, *, include_secrets: bool) -> None:
    if paths.database.exists():
        _assert_no_symlinks(paths.database)
        _copy_database(paths.database, staging / "archive.sqlite3")
    for name in ("media", "lancedb", "pages"):
        source = paths.data_dir / name
        if source.exists():
            _assert_no_symlinks(source)
            shutil.copytree(source, staging / name, symlinks=False)
    if paths.config_path.exists():
        _assert_no_symlinks(paths.config_path)
        target = staging / "config" / "config.toml"
        target.parent.mkdir(parents=True, exist_ok=True)
        text = paths.config_path.read_text(encoding="utf-8")
        target.write_text(text if include_secrets else _redact_config(text), encoding="utf-8")


def create_backup(
    paths: ArchivePaths, destination: Path, *, include_secrets: bool = False
) -> BackupManifest:
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="xbookmark-backup-") as temp:
        staging = Path(temp) / "payload"
        staging.mkdir()
        _stage_backup(paths, staging, include_secrets=include_secrets)
        files = tuple(
            BackupFile(
                path=file.relative_to(staging).as_posix(),
                size=file.stat().st_size,
                sha256=_sha256(file),
            )
            for file in sorted(staging.rglob("*"))
            if file.is_file()
        )
        manifest = BackupManifest(
            created_at=datetime.now(UTC).isoformat(),
            files=files,
        )
        manifest_path = staging / "manifest.json"
        manifest_path.write_text(
            json.dumps(manifest.model_dump(mode="json"), indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        fd, temporary_name = tempfile.mkstemp(
            prefix=destination.name + ".", suffix=".tmp", dir=destination.parent
        )
        os.close(fd)
        temporary = Path(temporary_name)
        try:
            with tarfile.open(temporary, "w:gz") as archive:
                for file in sorted(staging.rglob("*")):
                    if file.is_file():
                        archive.add(
                            file, arcname=file.relative_to(staging).as_posix(), recursive=False
                        )
            os.replace(temporary, destination)
        finally:
            temporary.unlink(missing_ok=True)
        return manifest


def _safe_member_name(name: str) -> str:
    path = PurePosixPath(name)
    if path.is_absolute() or not path.parts or any(part in {"", ".", ".."} for part in path.parts):
        raise ValueError(f"unsafe backup path: {name}")
    return path.as_posix()


def restore_backup(archive: Path, destination_root: Path) -> None:
    destination_root = destination_root.resolve()
    parent = destination_root.parent
    parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(archive, "r:gz") as bundle:
        members = bundle.getmembers()
        safe_members: dict[str, tarfile.TarInfo] = {}
        for member in members:
            name = _safe_member_name(member.name)
            if not member.isfile():
                raise ValueError(f"backup contains unsupported entry: {name}")
            safe_members[name] = member
        manifest_member = safe_members.get("manifest.json")
        if manifest_member is None:
            raise ValueError("backup is missing manifest.json")
        manifest_file = bundle.extractfile(manifest_member)
        if manifest_file is None:
            raise ValueError("backup manifest could not be read")
        manifest = BackupManifest.model_validate_json(manifest_file.read())
        expected = {item.path: item for item in manifest.files}
        actual = set(safe_members) - {"manifest.json"}
        if actual != set(expected):
            raise ValueError("backup contents do not match manifest")

        staging = Path(tempfile.mkdtemp(prefix=f".{destination_root.name}.restore-", dir=parent))
        previous: Path | None = None
        try:
            for name, item in expected.items():
                archive_member = safe_members.get(_safe_member_name(name))
                if archive_member is None:
                    raise ValueError(f"backup is missing manifest file: {name}")
                source = bundle.extractfile(archive_member)
                if source is None:
                    raise ValueError(f"backup file could not be read: {name}")
                target = staging / Path(name)
                target.parent.mkdir(parents=True, exist_ok=True)
                with target.open("wb") as handle:
                    shutil.copyfileobj(source, handle)
                if target.stat().st_size != item.size or _sha256(target) != item.sha256:
                    raise ValueError(f"backup hash mismatch: {name}")

            if destination_root.exists():
                previous = Path(
                    tempfile.mkdtemp(prefix=f".{destination_root.name}.previous-", dir=parent)
                )
                previous.rmdir()
                os.replace(destination_root, previous)
            os.replace(staging, destination_root)
            if previous is not None:
                shutil.rmtree(previous)
        except Exception:
            if staging.exists():
                shutil.rmtree(staging, ignore_errors=True)
            if previous is not None and previous.exists() and not destination_root.exists():
                os.replace(previous, destination_root)
            raise
