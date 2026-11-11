from __future__ import annotations

import ipaddress
import re
import socket
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from html import unescape
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse, urlsplit, urlunsplit

import httpx

Resolver = Callable[[str], list[str]]


class RetryableExtractionError(RuntimeError):
    def __init__(self, retry_after: float | None = None) -> None:
        super().__init__("retryable link extraction")
        self.retry_after = retry_after


def retry_delay(value: str | None) -> float | None:
    if value is None:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        try:
            return max(0.0, (parsedate_to_datetime(value) - datetime.now(UTC)).total_seconds())
        except (ValueError, TypeError):
            return None


class UnsafeURL(ValueError):
    pass


@dataclass(frozen=True)
class PublicHTTPTarget:
    url: str
    host_header: str
    sni_hostname: str


@dataclass(frozen=True)
class ExtractedPage:
    original_url: str
    resolved_url: str
    http_status: int | None
    content_type: str | None
    title: str | None
    author: str | None
    publication_date: str | None
    markdown: str
    text: str
    content_hash: str
    evidence_status: str = "partial"
    fetched_at: str | None = None
    retry_after: float | None = None


def socket_resolver(hostname: str) -> list[str]:
    results = socket.getaddrinfo(hostname, None, type=socket.SOCK_STREAM)
    return list(dict.fromkeys(str(item[4][0]) for item in results))


def _is_globally_routable(address: str) -> bool:
    ip = ipaddress.ip_address(address)
    return ip.is_global


def assert_public_http_url(url: str, resolver: Resolver = socket_resolver) -> None:
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"}:
        raise UnsafeURL("only http and https URLs are allowed")
    if parsed.username or parsed.password:
        raise UnsafeURL("URLs with embedded credentials are not allowed")
    hostname = parsed.hostname
    if not hostname:
        raise UnsafeURL("URL is missing a hostname")
    if hostname.lower() == "localhost" or hostname.lower().endswith(".localhost"):
        raise UnsafeURL("localhost URLs are not allowed")
    try:
        direct = ipaddress.ip_address(hostname)
    except ValueError:
        addresses = resolver(hostname)
    else:
        addresses = [str(direct)]
    if not addresses:
        raise UnsafeURL("hostname did not resolve")
    for address in addresses:
        if not _is_globally_routable(address):
            raise UnsafeURL(f"non-public target is not allowed: {address}")


def resolve_public_http_target(url: str, resolver: Resolver = socket_resolver) -> PublicHTTPTarget:
    assert_public_http_url(url, resolver=resolver)
    parsed = urlsplit(url)
    assert parsed.hostname is not None
    addresses = resolver(parsed.hostname)
    address = next((item for item in addresses if _is_globally_routable(item)), None)
    if address is None:
        raise UnsafeURL("hostname did not resolve to a public address")
    host = f"[{address}]" if ipaddress.ip_address(address).version == 6 else address
    if parsed.port is not None:
        host = f"{host}:{parsed.port}"
    pinned = urlunsplit((parsed.scheme, host, parsed.path, parsed.query, parsed.fragment))
    return PublicHTTPTarget(
        url=pinned,
        host_header=parsed.netloc,
        sni_hostname=parsed.hostname,
    )


class _ReadableHTML(HTMLParser):
    SKIP = {"script", "style", "svg", "noscript"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.skip_depth = 0
        self.title_depth = 0
        self.main_depth = 0
        self.text_parts: list[str] = []
        self.main_parts: list[str] = []
        self.title_parts: list[str] = []
        self.author: str | None = None
        self.publication_date: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        lower = tag.lower()
        if lower in self.SKIP:
            self.skip_depth += 1
        if lower == "title":
            self.title_depth += 1
        if lower in {"main", "article"}:
            self.main_depth += 1
        if lower == "meta":
            data = {key.lower(): value for key, value in attrs if value is not None}
            name = (data.get("name") or data.get("property") or "").lower()
            content = data.get("content")
            if content and name in {"author", "article:author"}:
                self.author = content.strip()
            if content and name in {
                "article:published_time",
                "date",
                "datepublished",
                "pubdate",
            }:
                self.publication_date = content.strip()

    def handle_endtag(self, tag: str) -> None:
        lower = tag.lower()
        if lower in self.SKIP and self.skip_depth:
            self.skip_depth -= 1
        if lower == "title" and self.title_depth:
            self.title_depth -= 1
        if lower in {"main", "article"} and self.main_depth:
            self.main_depth -= 1

    def handle_data(self, data: str) -> None:
        if self.skip_depth:
            return
        text = " ".join(data.split())
        if not text:
            return
        self.text_parts.append(text)
        if self.main_depth:
            self.main_parts.append(text)
        if self.title_depth:
            self.title_parts.append(text)


def _fallback_extract(html: str) -> tuple[str | None, str | None, str | None, str]:
    parser = _ReadableHTML()
    parser.feed(html)
    body = parser.main_parts or parser.text_parts
    text = "\n".join(body)
    title = " ".join(parser.title_parts).strip() or None
    return title, parser.author, parser.publication_date, text


def _content_hash(text: str) -> str:
    import hashlib

    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class LinkExtractor:
    def __init__(
        self,
        *,
        timeout_seconds: float = 15.0,
        max_bytes: int = 8 * 1024 * 1024,
        max_redirects: int = 5,
        resolver: Resolver = socket_resolver,
    ) -> None:
        self.timeout_seconds = timeout_seconds
        self.max_bytes = max_bytes
        self.max_redirects = max_redirects
        self.resolver = resolver

    def extract_bytes(
        self,
        url: str,
        payload: bytes,
        *,
        content_type: str | None = "text/html",
        status: int | None = 200,
        resolved_url: str | None = None,
        retry_after: str | None = None,
    ) -> ExtractedPage:
        if len(payload) > self.max_bytes:
            raise ValueError("linked page exceeded configured size limit")
        charset = "utf-8"
        if content_type and "charset=" in content_type.lower():
            charset = content_type.lower().split("charset=", 1)[1].split(";", 1)[0].strip()
        try:
            html = payload.decode(charset, errors="replace")
        except LookupError:
            html = payload.decode("utf-8", errors="replace")
        title: str | None = None
        author: str | None = None
        publication_date: str | None = None
        text = ""
        markdown = ""
        try:
            import trafilatura
        except ImportError:
            pass
        else:
            try:
                text = (
                    trafilatura.extract(
                        html,
                        output_format="txt",
                        include_links=True,
                        include_images=False,
                        favor_precision=True,
                    )
                    or ""
                )
                markdown = (
                    trafilatura.extract(
                        html,
                        output_format="markdown",
                        include_links=True,
                        include_images=False,
                        favor_precision=True,
                    )
                    or ""
                )
                metadata = trafilatura.extract_metadata(html)
                if metadata:
                    title = getattr(metadata, "title", None)
                    author = getattr(metadata, "author", None)
                    publication_date = getattr(metadata, "date", None)
            except Exception:
                text = ""
        if not text.strip():
            title, author, publication_date, text = _fallback_extract(html)
            markdown = text
        text = re.sub(r"\n{3,}", "\n\n", unescape(text)).strip()
        markdown = markdown.strip() or text
        evidence_status = "partial"
        if status in {401, 403, 404, 410}:
            evidence_status = "blocked"
        elif status == 429 or (status is not None and status >= 500):
            evidence_status = "retryable"
        elif status is None or not 200 <= status < 300:
            evidence_status = "blocked"
        elif not content_type or content_type.split(";", 1)[0].strip().lower() not in {
            "text/html",
            "application/xhtml+xml",
            "text/plain",
        }:
            evidence_status = "unsupported"
        elif not text:
            evidence_status = "empty"
        elif (title or "").strip().lower() in {"just a moment...", "access denied"} or (
            len(text) < 200
            and any(
                marker in text.lower()
                for marker in ("enable javascript", "verify you are human", "subscribe to continue")
            )
        ):
            evidence_status = "blocked"
        # Usable extraction does not prove full-source coverage.
        if evidence_status not in {"partial", "extracted"}:
            text = markdown = ""
        return ExtractedPage(
            evidence_status=evidence_status,
            retry_after=retry_delay(retry_after),
            original_url=url,
            resolved_url=resolved_url or url,
            http_status=status,
            content_type=content_type,
            title=title,
            author=author,
            publication_date=publication_date,
            markdown=markdown,
            text=text,
            content_hash=_content_hash(text),
        )

    def extract(self, url: str) -> ExtractedPage:
        deadline = time.monotonic() + self.timeout_seconds
        current = url
        assert_public_http_url(current, resolver=self.resolver)
        with httpx.Client(timeout=self.timeout_seconds, follow_redirects=False) as client:
            for _ in range(self.max_redirects + 1):
                if time.monotonic() >= deadline:
                    raise TimeoutError("linked page total time budget exceeded")
                target = resolve_public_http_target(current, resolver=self.resolver)
                with client.stream(
                    "GET",
                    target.url,
                    headers={
                        "Host": target.host_header,
                        "User-Agent": "x-bookmark-memory/0.1",
                    },
                    extensions={"sni_hostname": target.sni_hostname},
                ) as response:
                    if response.is_redirect:
                        location = response.headers.get("location")
                        if not location:
                            raise ValueError("redirect response did not include Location")
                        current = urljoin(current, location)
                        assert_public_http_url(current, resolver=self.resolver)
                        continue
                    chunks: list[bytes] = []
                    total = 0
                    for chunk in response.iter_bytes():
                        if time.monotonic() >= deadline:
                            raise TimeoutError("linked page total time budget exceeded")
                        total += len(chunk)
                        if total > self.max_bytes:
                            raise ValueError("linked page exceeded configured size limit")
                        chunks.append(chunk)
                    return self.extract_bytes(
                        url,
                        b"".join(chunks),
                        content_type=response.headers.get("content-type"),
                        status=response.status_code,
                        resolved_url=current,
                        retry_after=response.headers.get("retry-after"),
                    )
        raise ValueError("linked page exceeded configured redirect limit")
