#!/usr/bin/env python3
"""Cross-platform installer & environment probe for the external FizzBee CLI (`fizz`).

Downloads upstream `fizzbee-io/fizzbee` release archives into `~/.quadgate/tools/fizzbee/`
on supported native platforms (`linux` / `darwin`), and gives clear Windows fallback diagnostics
when WSL2 / Docker are absent (QuadGate falls back cleanly to built-in `python_bfs`).
"""

from __future__ import annotations

import argparse
import io
import json
import platform
import stat
import tarfile
import urllib.request
from pathlib import Path
from typing import Any

DEFAULT_FIZZBEE_VERSION = "v0.5.4"
_RELEASE_BASE = "https://github.com/fizzbee-io/fizzbee/releases/download"


def _target_asset_name(version: str = DEFAULT_FIZZBEE_VERSION) -> tuple[str | None, str | None]:
    sys_name = platform.system().lower()
    mach = platform.machine().lower()
    arch = "arm" if any(tok in mach for tok in ("arm", "aarch64")) else "x86"

    if sys_name == "linux":
        return f"fizzbee-{version}-linux_{arch}.tar.gz", "linux"
    if sys_name == "darwin":
        return f"fizzbee-{version}-macos_{arch}.tar.gz", "darwin"
    if sys_name == "windows":
        return None, "windows"
    return None, sys_name


def install_fizzbee(
    *,
    version: str = DEFAULT_FIZZBEE_VERSION,
    install_dir: Path | None = None,
) -> dict[str, Any]:
    """Install FizzBee external binary on Linux/macOS or report clean fallback status on Windows."""
    target_dir = (install_dir or (Path.home() / ".quadgate" / "tools" / "fizzbee")).expanduser()
    asset_name, os_kind = _target_asset_name(version)

    if os_kind == "windows" or asset_name is None:
        return {
            "status": "unsupported_native_os",
            "installed": False,
            "os": os_kind,
            "version": version,
            "fallback_backend": "python_bfs",
            "message": (
                f"Upstream fizzbee-io/fizzbee {version} publishes Linux and macOS tarballs only "
                "(no native Windows .exe asset). QuadGate automatically uses its built-in "
                "`python_bfs` + `z3` solvers on Windows, or run FizzBee via WSL2/Docker: "
                "`docker run --rm -v %CD%:/workspace ghcr.io/fizzbee-io/fizzbee:latest Spec.fizz`."
            ),
        }

    url = f"{_RELEASE_BASE}/{version}/{asset_name}"
    target_dir.mkdir(parents=True, exist_ok=True)
    with urllib.request.urlopen(url, timeout=60) as resp:
        raw_bytes = resp.read()

    with tarfile.open(fileobj=io.BytesIO(raw_bytes), mode="r:gz") as tf:
        members = tf.getmembers()
        strip_prefix = ""
        if members and "/" in members[0].name:
            first_root = members[0].name.split("/", 1)[0]
            if all(m.name == first_root or m.name.startswith(f"{first_root}/") for m in members):
                strip_prefix = f"{first_root}/"
        for member in members:
            rel_name = member.name[len(strip_prefix) :] if strip_prefix else member.name
            if not rel_name or rel_name.startswith("/") or ".." in Path(rel_name).parts:
                continue
            dest = target_dir / rel_name
            if member.isdir():
                dest.mkdir(parents=True, exist_ok=True)
            elif member.isfile():
                dest.parent.mkdir(parents=True, exist_ok=True)
                extracted = tf.extractfile(member)
                if extracted is not None:
                    dest.write_bytes(extracted.read())
                    if member.mode & 0o111:
                        dest.chmod(dest.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP)

    fizz_bin = target_dir / "fizz"
    if fizz_bin.is_file():
        fizz_bin.chmod(fizz_bin.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP)

    return {
        "status": "installed" if fizz_bin.is_file() else "error",
        "installed": fizz_bin.is_file(),
        "os": os_kind,
        "version": version,
        "binary_path": str(fizz_bin),
        "url": url,
        "env_hint": f'export PATH="{target_dir}:$PATH"',
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Install external FizzBee CLI (fizz) for QuadGate Level 1 formal verification."
    )
    parser.add_argument("--version", default=DEFAULT_FIZZBEE_VERSION)
    parser.add_argument("--dir", default=None, help="Override install directory.")
    parser.add_argument("--json", action="store_true", help="Emit JSON output.")
    ns = parser.parse_args(argv)

    result = install_fizzbee(
        version=str(ns.version),
        install_dir=Path(ns.dir) if ns.dir else None,
    )
    if ns.json:
        print(json.dumps(result, indent=2))
    else:
        print(result.get("message") or json.dumps(result, indent=2))
    # Unsupported native OS without error still keeps QuadGate working via python_bfs.
    return 1 if result.get("status") == "error" else 0


if __name__ == "__main__":
    raise SystemExit(main())
