from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path


def _write_executable(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    path.chmod(0o755)


def test_install_service_uses_project_venv_for_sync_dependencies(tmp_path: Path) -> None:
    project = tmp_path / "project"
    script = project / "scripts" / "install-service.sh"
    script.parent.mkdir(parents=True)
    shutil.copy2(Path(__file__).parents[1] / "scripts" / "install-service.sh", script)

    xbookmark = project / ".venv" / "bin" / "xbookmark"
    tweetxvault = project / ".venv" / "bin" / "tweetxvault"
    _write_executable(xbookmark, "#!/bin/sh\nexit 0\n")
    _write_executable(tweetxvault, "#!/bin/sh\nexit 0\n")

    fake_bin = tmp_path / "fake-bin"
    _write_executable(fake_bin / "uname", "#!/bin/sh\necho Linux\n")
    _write_executable(fake_bin / "systemctl", "#!/bin/sh\nexit 0\n")

    home = tmp_path / "home"
    env = os.environ.copy()
    env.update({"HOME": str(home), "PATH": f"{fake_bin}:/usr/bin:/bin"})
    env.pop("XBOOKMARK_BIN", None)
    env.pop("XBOOKMARK_TWEETXVAULT_EXECUTABLE", None)

    result = subprocess.run([str(script)], env=env, text=True, capture_output=True)

    assert result.returncode == 0, result.stderr
    service = (home / ".config/systemd/user/xbookmark-sync.service").read_text(
        encoding="utf-8"
    )
    assert f"ExecStart={xbookmark} sync --enrich-budget 100" in service
    assert (
        f'Environment="XBOOKMARK_TWEETXVAULT_EXECUTABLE={tweetxvault}"' in service
    )
