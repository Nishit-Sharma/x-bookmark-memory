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
  : > "$dir/tweetxvault-guarded"
  : > "$dir/tweetxvault-guarded-helium"
fi
""",
    )

    home = tmp_path / "home"
    env = os.environ.copy()
    env.update({"HOME": str(home), "PYTHON": str(fake_python)})
    result = subprocess.run([str(script)], env=env, text=True, capture_output=True)

    assert result.returncode == 0, result.stderr
    assert (project / ".candidate-install/bin/xbookmark").is_symlink()
    assert (project / ".candidate-install/bin/tweetxvault").is_symlink()
    assert (project / ".candidate-install/bin/tweetxvault-helium").is_symlink()
    installed_skill = project / ".candidate-install/skills/x-bookmarks/SKILL.md"
    assert installed_skill.read_text(encoding="utf-8") == skill.read_text(encoding="utf-8")
    assert not (home / "Library/LaunchAgents").exists()
    assert not (home / ".config/systemd").exists()

    second = subprocess.run([str(script)], env=env, text=True, capture_output=True)
    assert second.returncode == 2
    assert "Refusing to replace" in second.stderr
    assert not (home / ".local/bin/xbookmark").exists()


def test_relative_layouts_link_every_public_command_to_the_staged_app(tmp_path: Path) -> None:
    project = tmp_path / "project"
    script = project / "scripts/install-agent.sh"
    script.parent.mkdir(parents=True)
    skill = project / "skills/x-bookmarks/SKILL.md"
    skill.parent.mkdir(parents=True)
    source = Path(__file__).parents[1]
    shutil.copy2(source / "scripts/install-agent.sh", script)
    shutil.copy2(source / "skills/x-bookmarks/SKILL.md", skill)
    fake = tmp_path / "fake-python"
    _write_executable(
        fake,
        """#!/bin/sh
set -eu
if [ "$1" = "-m" ] && [ "$2" = "venv" ]; then
  printf '%s\\n' "$3" >> "$INSTALL_PROVISION_LOG"
  mkdir -p "$3/bin"
  cp "$0" "$3/bin/python"
elif [ "$1" = "-m" ] && [ "$2" = "pip" ]; then
  dir=$(dirname "$0")
  for command in xbookmark tweetxvault-guarded tweetxvault-guarded-helium; do
    : > "$dir/$command"
  done
fi
""",
    )
    # Both cases run the actual installer shell. Only Python provisioning is fake.
    for case, relative_other_paths in [("relative-app", False), ("all-relative", True)]:
        cwd = tmp_path / case
        cwd.mkdir()
        app = "app space ' quote/runtime"
        source_dir = "distinct source ' path/runtime"
        public = "public commands ' path"
        skills = "skills chosen ' path"
        chosen_bin = Path(public) if relative_other_paths else cwd / public
        chosen_skills = Path(skills) if relative_other_paths else cwd / skills
        log = cwd / "provisioned.txt"
        env = {
            **os.environ,
            "PYTHON": str(fake),
            "XBOOKMARK_RUNTIME_DIR": app,
            "XBOOKMARK_SOURCE_RUNTIME_DIR": source_dir,
            "XBOOKMARK_BIN_DIR": str(chosen_bin),
            "XBOOKMARK_SKILLS_DIR": str(chosen_skills),
            "INSTALL_PROVISION_LOG": str(log),
        }
        result = subprocess.run([str(script)], cwd=cwd, env=env, text=True, capture_output=True)
        assert result.returncode == 0, result.stderr
        for name, target in [
            ("xbookmark", "xbookmark"),
            ("tweetxvault", "tweetxvault-guarded"),
            ("tweetxvault-helium", "tweetxvault-guarded-helium"),
        ]:
            link = cwd / public / name
            assert link.is_symlink()
            assert link.exists(), f"{name}: dangling target {os.readlink(link)}"
            assert Path(os.readlink(link)).is_absolute()
            assert link.resolve() == (cwd / app / "bin" / target).resolve()
        assert (cwd / source_dir / "bin/python").is_file()
        assert [Path(p) for p in log.read_text().splitlines()] == [
            (cwd / app).resolve(),
            (cwd / source_dir).resolve(),
        ]
        assert (cwd / skills / "x-bookmarks/SKILL.md").is_file()
        second = subprocess.run([str(script)], cwd=cwd, env=env, text=True, capture_output=True)
        assert second.returncode == 2
