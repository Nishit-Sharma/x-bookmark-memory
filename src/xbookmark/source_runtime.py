"""Checked base-only upstream runtime. Standalone bootstrap uses stdlib only."""

from __future__ import annotations

import hashlib
import importlib.metadata
import importlib.util
import json
import re
import runpy
import sys
import sysconfig
from pathlib import Path
from typing import Any, cast

FORBIDDEN = (
    "onnxruntime",
    "tokenizers",
    "huggingface_hub",
    "fastembed",
    "torch",
    "transformers",
    "faster_whisper",
)
UPSTREAM = {
    "tweetxvault/sync.py": "38ae8d0e5e3d6564b1fe1b7d4c912136cc2183465b68c32f301118b80d4b1ad1",
    "tweetxvault/embed.py": "d4c3028d5206921f17f8945bab33a2b11133f5ac9fdb3c4b785a6087b0b9ea90",
    "tweetxvault/cli.py": "0491b41dd98c3c41e79007238c4b67cff11e523e3e270b7c93610f75ac389b7e",
}


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def site_path(runtime: Path) -> Path:
    return (
        runtime
        / "lib"
        / f"python{sys.version_info.major}.{sys.version_info.minor}"
        / "site-packages"
    )


def inventory(site: Path) -> dict[str, str]:
    result = {}
    for p in sorted(site.rglob("*")):
        if p.is_symlink():
            raise RuntimeError("isolated source runtime refused: symlink in packages")
        if p.is_file():
            if p.suffix == ".pth" or p.name in {"sitecustomize.py", "usercustomize.py"}:
                raise RuntimeError("isolated source runtime refused: startup hook")
            result[str(p.relative_to(site))] = digest(p)
    return result


def seal(runtime: Path, lock: Path) -> None:
    """Install-time operation on a new candidate source venv only."""
    site = site_path(runtime)
    pins = {}
    for line in lock.read_text().splitlines():
        if line.startswith("#") or not line.strip():
            continue
        match = re.fullmatch(r"([A-Za-z0-9_.-]+)==([^ ]+) --hash=sha256:[a-f0-9]{64}", line)
        if not match:
            raise RuntimeError("isolated source runtime refused: invalid lock")
        pins[re.sub(r"[-_.]+", "-", match[1]).lower()] = match[2]
    actual = {
        re.sub(r"[-_.]+", "-", d.metadata["Name"]).lower(): d.version
        for d in importlib.metadata.distributions(path=[str(site)])
    }
    # ensurepip is interpreter supplied; not imported by source CLI. Record its
    # version/files too, but never silently allow other unlocked distributions.
    if {k: v for k, v in actual.items() if k != "pip"} != pins:
        raise RuntimeError("isolated source runtime refused: dependency lock mismatch")
    if actual.get("tweetxvault") != "0.2.5":
        raise RuntimeError("isolated source runtime refused: upstream version")
    for name, expected in UPSTREAM.items():
        if digest(site / name) != expected:
            raise RuntimeError("isolated source runtime refused: upstream source drift")
    files = inventory(site)
    registered = {
        str(Path(str(f)))
        for d in importlib.metadata.distributions(path=[str(site)])
        for f in d.files or []
        if not str(f).startswith("../")
    }
    if set(files) != registered:
        raise RuntimeError("isolated source runtime refused: unregistered package files")
    for name in FORBIDDEN:
        if (site / name).exists() or (site / (name + ".py")).exists():
            raise RuntimeError("isolated source runtime refused: model dependency")
    manifest = {
        "format": 1,
        "python": list(sys.version_info[:2]),
        "platform": sysconfig.get_platform(),
        "lock_sha256": digest(lock),
        "distributions": actual,
        "files": files,
        "entry_sha256": digest(runtime / "bin/tweetxvault"),
    }
    (runtime / "source-runtime.json").write_text(json.dumps(manifest, sort_keys=True) + "\n")


def verify(runtime: Path, lock: Path) -> dict[str, Any]:
    if not (sys.flags.isolated and sys.flags.no_site and sys.flags.dont_write_bytecode):
        raise RuntimeError("isolated source runtime refused: require -I -S -B")
    if Path(sys.executable).parent.parent.absolute() != runtime.absolute():
        raise RuntimeError("isolated source runtime refused: wrong interpreter")
    if "include-system-site-packages = false" not in (runtime / "pyvenv.cfg").read_text():
        raise RuntimeError("isolated source runtime refused: system packages enabled")
    manifest = cast(dict[str, Any], json.loads((runtime / "source-runtime.json").read_text()))
    if (
        manifest["python"] != list(sys.version_info[:2])
        or manifest["platform"] != sysconfig.get_platform()
    ):
        raise RuntimeError("isolated source runtime refused: platform mismatch")
    if manifest["lock_sha256"] != digest(lock):
        raise RuntimeError("isolated source runtime refused: lock drift")
    site = site_path(runtime)
    if (
        inventory(site) != manifest["files"]
        or digest(runtime / "bin/tweetxvault") != manifest["entry_sha256"]
    ):
        raise RuntimeError("isolated source runtime refused: package or entry drift")
    if manifest["distributions"].get("tweetxvault") != "0.2.5":
        raise RuntimeError("isolated source runtime refused: upstream version")
    for name, expected in UPSTREAM.items():
        if digest(site / name) != expected:
            raise RuntimeError("isolated source runtime refused: upstream source drift")
    base = Path(sys.base_prefix).resolve()
    if any(not Path(p).resolve().is_relative_to(base) for p in sys.path):
        raise RuntimeError("isolated source runtime refused: foreign startup import path")
    # -S avoids .pth/sitecustomize. Append only the sealed site, without addsitedir.
    sys.path.append(str(site))
    for name in FORBIDDEN:
        if name in sys.modules or importlib.util.find_spec(name) is not None:
            raise RuntimeError("isolated source runtime refused: model dependency")
    return manifest


def thread_options(args: list[str]) -> dict[str, str]:
    if len(args) < 6 or args[:2] != ["thread", "read"]:
        raise RuntimeError("isolated source runtime refused: thread selection")
    if not all(re.fullmatch(r"[A-Za-z0-9_-]{1,128}", value) for value in args[2:4]):
        raise RuntimeError("isolated source runtime refused: thread identity")
    tail = args[4:]
    options = {}
    while tail:
        key = tail.pop(0)
        if key not in {"--timeout", "--browser", "--profile-path"} or key in options or not tail:
            raise RuntimeError("isolated source runtime refused: thread option")
        options[key] = tail.pop(0)
    if not 0 < float(options.get("--timeout", "0")) <= 90:
        raise RuntimeError("isolated source runtime refused: thread budget")
    return options


def check_args(args: list[str]) -> None:
    if args[:2] == ["thread", "read"]:
        thread_options(args)
        return
    if args in [["sync", "bookmarks", "--help"], ["articles", "refresh", "--help"]]:
        return
    operation = args[:2]
    tail = args[2:]
    if operation == ["export", "json"]:
        if len(args) != 6 or args[2:5] != ["--collection", "bookmarks", "--out"]:
            raise RuntimeError("isolated source runtime refused: unsupported export")
        return
    required = {
        "--backfill",
        "--skip-enrich",
        "--skip-articles",
        "--skip-media",
        "--skip-unfurl",
        "--skip-threads",
    }
    ids = []
    if operation == ["articles", "refresh"]:
        while tail and not tail[0].startswith("--"):
            ids.append(tail.pop(0))
        if not 1 <= len(ids) <= 10 or not all(i.isdecimal() for i in ids):
            raise RuntimeError("isolated source runtime refused: article selection")
        flags = set()
        cap = 10
    elif operation == ["sync", "bookmarks"]:
        flags = required
        cap = 5
    else:
        raise RuntimeError("isolated source runtime refused: unsupported operation")
    values = {"--limit", "--browser", "--profile-path"}
    parsed = {}
    while tail:
        option = tail.pop(0)
        if option in parsed or option not in flags | values:
            raise RuntimeError("isolated source runtime refused: unsupported or duplicate option")
        if option in flags:
            parsed[option] = ""
        else:
            if not tail or tail[0].startswith("--"):
                raise RuntimeError("isolated source runtime refused: missing option value")
            parsed[option] = tail.pop(0)
    if not flags.issubset(parsed) or not 1 <= int(parsed.get("--limit", "0")) <= cap:
        raise RuntimeError("isolated source runtime refused: work budget")


def dispatch(runtime: Path, args: list[str], *, helium: bool = False) -> None:
    check_args(args)
    if args[:2] == ["thread", "read"]:
        import asyncio
        from types import SimpleNamespace

        options = thread_options(args)
        browser = "helium" if helium else options.get("--browser")
        reader = runpy.run_path(str(Path(__file__).with_name("author_threads.py")))
        settings = SimpleNamespace(
            tweetxvault_source_runtime=None,
            tweetxvault_browser=browser,
            tweetxvault_profile_path=Path(options["--profile-path"])
            if "--profile-path" in options
            else None,
            tweetxvault_timeout_seconds=float(options["--timeout"]),
        )
        result = asyncio.run(
            asyncio.wait_for(
                reader["_live_thread"](args[2], args[3], settings),
                timeout=settings.tweetxvault_timeout_seconds,
            )
        )
        print(json.dumps(result, ensure_ascii=False))
        return
    if helium:
        compat = runpy.run_path(str(Path(__file__).with_name("helium.py")))
        compat["install_helium_support"]()
        compat["install_tweetxvault_lancedb_null_vector_compatibility"]()
    sys.argv = [str(runtime / "bin/tweetxvault"), *args]
    runpy.run_path(sys.argv[0], run_name="__main__")


def main() -> None:
    try:
        if sys.argv[1] == "seal":
            seal(Path(sys.argv[2]), Path(sys.argv[3]))
            return
        runtime, lock = Path(sys.argv[1]), Path(sys.argv[2])
        args = sys.argv[3:]
        helium = bool(args and args[0] == "--helium")
        if helium:
            args = args[1:]
        verify(runtime, lock)
        dispatch(runtime, args, helium=helium)
    except (RuntimeError, ValueError, OSError, KeyError, IndexError):
        # No raw paths, package diagnostics or subprocess strings cross the boundary.
        print("isolated source runtime refused: verification or operation failed", file=sys.stderr)
        raise SystemExit(2) from None


if __name__ == "__main__":
    main()
