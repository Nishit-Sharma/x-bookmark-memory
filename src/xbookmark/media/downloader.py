from __future__ import annotations

import hashlib
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

import httpx

from xbookmark.enrich.links import (
    Resolver,
    assert_public_http_url,
    resolve_public_http_target,
    socket_resolver,
)
from xbookmark.media.manifest import content_path, sanitize_extension


@dataclass(frozen=True)
class MediaAsset:
    sha256: str
    path: Path
    relative_path: str
    size_bytes: int


class MediaDownloader:
    def __init__(
        self,
        data_dir: Path,
        *,
        max_bytes: int = 250 * 1024 * 1024,
        timeout_seconds: float = 30.0,
        resolver: Resolver = socket_resolver,
    ) -> None:
        self.data_dir = data_dir
        self.max_bytes = max_bytes
        self.timeout_seconds = timeout_seconds
        self.resolver = resolver

    def _finish_temp(self, temp_path: Path, digest: str, extension: str, size: int) -> MediaAsset:
        destination = content_path(self.data_dir, digest, extension)
        destination.parent.mkdir(parents=True, exist_ok=True)
        if destination.exists():
            temp_path.unlink(missing_ok=True)
        else:
            os.replace(temp_path, destination)
        return MediaAsset(
            sha256=digest,
            path=destination,
            relative_path=str(destination.relative_to(self.data_dir)),
            size_bytes=size,
        )

    def import_file(self, source: Path, *, extension: str | None = None) -> MediaAsset:
        if not source.is_file():
            raise FileNotFoundError(source)
        suffix = extension or source.suffix or "bin"
        hasher = hashlib.sha256()
        size = 0
        temp_dir = self.data_dir / "media" / ".tmp"
        temp_dir.mkdir(parents=True, exist_ok=True)
        fd, name = tempfile.mkstemp(prefix="import-", dir=temp_dir)
        temp_path = Path(name)
        try:
            with os.fdopen(fd, "wb") as out, source.open("rb") as incoming:
                while chunk := incoming.read(1024 * 1024):
                    size += len(chunk)
                    if size > self.max_bytes:
                        raise ValueError("media exceeded configured size limit")
                    hasher.update(chunk)
                    out.write(chunk)
            return self._finish_temp(temp_path, hasher.hexdigest(), suffix, size)
        except Exception:
            temp_path.unlink(missing_ok=True)
            raise

    def download(self, url: str) -> MediaAsset:
        assert_public_http_url(url, resolver=self.resolver)
        extension = Path(urlparse(url).path).suffix or "bin"
        temp_dir = self.data_dir / "media" / ".tmp"
        temp_dir.mkdir(parents=True, exist_ok=True)
        fd, name = tempfile.mkstemp(prefix="download-", dir=temp_dir)
        temp_path = Path(name)
        hasher = hashlib.sha256()
        size = 0
        try:
            with (
                os.fdopen(fd, "wb") as out,
                httpx.Client(timeout=self.timeout_seconds, follow_redirects=False) as client,
            ):
                current = url
                for _ in range(6):
                    target = resolve_public_http_target(current, resolver=self.resolver)
                    with client.stream(
                        "GET",
                        target.url,
                        headers={"Host": target.host_header},
                        extensions={"sni_hostname": target.sni_hostname},
                    ) as response:
                        if response.is_redirect:
                            location = response.headers.get("location")
                            if not location:
                                raise ValueError("media redirect lacked Location")
                            from urllib.parse import urljoin

                            current = urljoin(current, location)
                            continue
                        response.raise_for_status()
                        content_type = response.headers.get("content-type", "")
                        if "/" in content_type:
                            guessed = content_type.split("/", 1)[1].split(";", 1)[0]
                            if guessed:
                                extension = sanitize_extension(guessed)
                        for chunk in response.iter_bytes():
                            size += len(chunk)
                            if size > self.max_bytes:
                                raise ValueError("media exceeded configured size limit")
                            hasher.update(chunk)
                            out.write(chunk)
                        break
                else:
                    raise ValueError("media exceeded redirect limit")
            return self._finish_temp(temp_path, hasher.hexdigest(), extension, size)
        except Exception:
            temp_path.unlink(missing_ok=True)
            raise
