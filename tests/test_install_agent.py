from __future__ import annotations

import os
import shutil
import subprocess
import tomllib
from pathlib import Path


def test_core_install_includes_socks_proxy_support() -> None:
    project = Path(__file__).parents[1] / "pyproject.toml"
    dependencies = tomllib.loads(project.read_text(encoding="utf-8"))["project"]["dependencies"]

    assert any(dependency.startswith("httpx[socks]") for dependency in dependencies)


def _write_executable(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    path.chmod(0o755)


def test_install_agent_installs_cli_and_skill_without_services(tmp_path: Path) -> None:
    project = tmp_path / "project"
    script = project / "scripts" / "install-agent.sh"
    skill = project / "skills" / "x-bookmarks" / "SKILL.md"
    script.parent.mkdir(parents=True)
    skill.parent.mkdir(parents=True)
    source = Path(__file__).parents[1]
    shutil.copy2(source / "scripts" / "install-agent.sh", script)
    shutil.copy2(source / "skills" / "x-bookmarks" / "SKILL.md", skill)

    fake_python = tmp_path / "python3.12"
    _write_executable(
        fake_python,
        """#!/bin/sh
set -eu
if [ "$1" = "-m" ] && [ "$2" = "venv" ]; then
  mkdir -p "$3/bin"
  cp "$0" "$3/bin/python"
elif [ "$1" = "-m" ] && [ "$2" = "pip" ]; then
  dir=$(dirname "$0")
  : > "$dir/xbookmark"
  : > "$dir/tweetxvault"
  : > "$dir/tweetxvault-helium"
fi
""",
    )

    home = tmp_path / "home"
    env = os.environ.copy()
    env.update({"HOME": str(home), "PYTHON": str(fake_python)})
    result = subprocess.run([str(script)], env=env, text=True, capture_output=True)

    assert result.returncode == 0, result.stderr
    assert (home / ".local/bin/xbookmark").is_symlink()
    assert (home / ".local/bin/tweetxvault").is_symlink()
    assert (home / ".local/bin/tweetxvault-helium").is_symlink()
    installed_skill = home / ".codex/skills/x-bookmarks/SKILL.md"
    assert installed_skill.read_text(encoding="utf-8") == skill.read_text(encoding="utf-8")
    assert not (home / "Library/LaunchAgents").exists()
    assert not (home / ".config/systemd").exists()
