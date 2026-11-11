import json

import pytest

from xbookmark.deployment import source_runtime_path, write_layout


def test_relative_persisted_path_is_refused(tmp_path, monkeypatch):
    monkeypatch.delenv("XBOOKMARK_TWEETXVAULT_SOURCE_RUNTIME", raising=False)
    (tmp_path / "xbookmark-source.json").write_text(
        json.dumps({"format": 1, "source_runtime": "../unreviewed"})
    )
    with pytest.raises(RuntimeError, match="absolute"):
        source_runtime_path(tmp_path)


def test_staging_never_overwrites_existing_layout(tmp_path):
    app = tmp_path / "app"
    app.mkdir()
    (app / "xbookmark-source.json").write_text("preserve me")
    with pytest.raises(RuntimeError, match="refusing existing"):
        write_layout(app, tmp_path / "source")
    assert (app / "xbookmark-source.json").read_text() == "preserve me"
