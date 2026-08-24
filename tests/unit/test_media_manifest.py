from pathlib import Path

from xbookmark.media.manifest import content_path


def test_content_path_uses_hash_tree_and_safe_extension(tmp_path: Path) -> None:
    digest = "abcdef0123456789" * 4

    path = content_path(tmp_path, digest, ".JPG?bad")

    assert path == tmp_path / "media" / "sha256" / "ab" / "cd" / f"{digest}.jpgbad"
