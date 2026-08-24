from pathlib import Path

from xbookmark.media.downloader import MediaDownloader


def test_local_media_import_is_content_addressed_and_idempotent(tmp_path: Path) -> None:
    source = tmp_path / "source.bin"
    source.write_bytes(b"same media bytes")
    downloader = MediaDownloader(tmp_path / "archive")

    first = downloader.import_file(source, extension="bin")
    second = downloader.import_file(source, extension="bin")

    assert first.sha256 == second.sha256
    assert first.path == second.path
    assert first.path.read_bytes() == b"same media bytes"
