"""Actual generated public shell boundary and custom deployment layout."""

import hashlib
import json
import os
import runpy
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from xbookmark import bundle
from xbookmark.config import Settings

ROOT = Path(__file__).parents[2]
RUNTIME = os.getenv("XBOOKMARK_TEST_SOURCE_RUNTIME")
pytestmark = pytest.mark.skipif(
    not RUNTIME, reason="requires explicitly staged base source runtime"
)


def stage(tmp_path, app_name="custom-app"):
    app = tmp_path / app_name
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(app)], check=True)
    package = app / "lib/python3.12/site-packages/xbookmark"
    shutil.copytree(ROOT / "src/xbookmark", package)
    deployment = ROOT / "src/xbookmark/deployment.py"
    if deployment.exists():
        runpy.run_path(str(deployment))["write_layout"](app, Path(RUNTIME))
    else:
        # Reproduce the checkpoint's ordinary setuptools console wrapper.
        for name, entry in [
            ("tweetxvault-guarded", "entry"),
            ("tweetxvault-guarded-helium", "entry_helium"),
        ]:
            p = app / "bin" / name
            p.write_text(
                f"#!{app}/bin/python\nfrom xbookmark.source_runtime import {entry}\n{entry}()\n"
            )
            p.chmod(0o755)
    return app


@pytest.mark.parametrize("name", ["tweetxvault-guarded", "tweetxvault-guarded-helium"])
def test_ir14_generated_public_launcher_isolates_before_any_app_import(tmp_path, name):
    app = stage(tmp_path)
    marker = tmp_path / "STARTUP_RAN"
    (app / "lib/python3.12/site-packages/foreign.pth").write_text(
        f"import pathlib; pathlib.Path({str(marker)!r}).touch()\n"
    )
    hostile = tmp_path / "hostile/xbookmark"
    hostile.mkdir(parents=True)
    (hostile / "__init__.py").write_text("")
    (hostile / "source_runtime.py").write_text(
        'def entry():\n print("FOREIGN_ENTRY")\ndef entry_helium():\n print("FOREIGN_ENTRY")\n'
    )
    result = subprocess.run(
        [str(app / "bin" / name), "sync", "bookmarks", "--help"],
        env={**os.environ, "PYTHONPATH": str(hostile.parent)},
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert "FOREIGN_ENTRY" not in result.stdout
    assert not marker.exists()
    assert result.returncode == 0, result.stderr
    assert "Sync bookmarked tweets" in result.stdout + result.stderr


def test_ir15_custom_source_path_shared_by_settings_launchers_and_bundle(tmp_path, monkeypatch):
    app = stage(tmp_path, "custom app 'quoted")
    monkeypatch.setattr(sys, "prefix", str(app))
    monkeypatch.setenv("XBOOKMARK_CONFIG_PATH", str(tmp_path / "missing.toml"))
    monkeypatch.delenv("XBOOKMARK_TWEETXVAULT_SOURCE_RUNTIME", raising=False)
    monkeypatch.setattr(bundle, "version", lambda name: "0.2.0")
    chosen = Path(RUNTIME).resolve()
    assert Settings.load().tweetxvault_source_runtime == chosen
    provenance = bundle.manifest(ROOT)
    assert provenance["dependencies"]["tweetxvault_source"] == "0.2.5"
    assert (
        provenance["source_runtime_manifest_sha256"]
        == hashlib.sha256((chosen / "source-runtime.json").read_bytes()).hexdigest()
    )
    assert json.loads((app / "xbookmark-source.json").read_text())["source_runtime"] == str(chosen)
    # A session override can choose a different checked adapter runtime; it must
    # not rewrite provenance of the staged, concretely bound public launchers.
    override = tmp_path / "explicit-runtime-override"
    monkeypatch.setenv("XBOOKMARK_TWEETXVAULT_SOURCE_RUNTIME", str(override))
    assert Settings.load().tweetxvault_source_runtime == override
    assert (
        bundle.manifest(ROOT)["source_runtime_manifest_sha256"]
        == provenance["source_runtime_manifest_sha256"]
    )
    result = subprocess.run(
        [str(app / "bin/tweetxvault-guarded"), "sync", "bookmarks", "--help"],
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert result.returncode == 0, result.stderr
