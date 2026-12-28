"""Run one pinned version of a lint tool that is not a Python package.

The version of shellcheck on a GitHub runner, and in the container of the actionlint action, changes without a
commit in this repository. A new rule then turned the main branch red. Here the version and the SHA-256 of each
download are written down, so a new version arrives in a pull request, and a developer runs what CI runs.

Usage:
  uv run python scripts/lint_tools.py shellcheck [arguments]
  uv run python scripts/lint_tools.py actionlint [arguments]

Without arguments, each tool checks every file of its kind that git tracks.

To take a new version, change the entry in TOOLS. ``gh api repos/<owner>/<repo>/releases/tags/<tag>`` lists the
digest of each file.
"""

from __future__ import annotations

import hashlib
import io
import os
import platform
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


@dataclass(frozen=True)
class Tool:
    version: str
    url: str
    # (system, machine) -> (name of the platform in the URL, SHA-256 of the archive)
    archives: dict[tuple[str, str], tuple[str, str]]


TOOLS = {
    "shellcheck": Tool(
        version="0.12.0",
        url="https://github.com/koalaman/shellcheck/releases/download/v{version}/shellcheck-v{version}.{name}.tar.gz",
        archives={
            ("linux", "x86_64"): (
                "linux.x86_64",
                "11b3672390576d2dc9d7172d52d51a90f917100b07e0f840a1a96bcc6bc9294e",
            ),
            ("linux", "arm64"): (
                "linux.aarch64",
                "67c620344c90f87fe229844d537bc45499c9e6bb93efeb136d0ccf05b6f51aed",
            ),
            ("darwin", "x86_64"): (
                "darwin.x86_64",
                "5d7d970bb3b1f4bbc085bb832931732628969873df9e13678cd0204ab540fc65",
            ),
            ("darwin", "arm64"): (
                "darwin.aarch64",
                "c014f7e5f766d68c9ce6f2cd322f8c2b7e531dc7ad7f008b30ec76b6d606a307",
            ),
        },
    ),
    "actionlint": Tool(
        version="1.7.12",
        url="https://github.com/rhysd/actionlint/releases/download/v{version}/actionlint_{version}_{name}.tar.gz",
        archives={
            ("linux", "x86_64"): (
                "linux_amd64",
                "8aca8db96f1b94770f1b0d72b6dddcb1ebb8123cb3712530b08cc387b349a3d8",
            ),
            ("linux", "arm64"): (
                "linux_arm64",
                "325e971b6ba9bfa504672e29be93c24981eeb1c07576d730e9f7c8805afff0c6",
            ),
            ("darwin", "x86_64"): (
                "darwin_amd64",
                "5b44c3bc2255115c9b69e30efc0fecdf498fdb63c5d58e17084fd5f16324c644",
            ),
            ("darwin", "arm64"): (
                "darwin_arm64",
                "aba9ced2dee8d27fecca3dc7feb1a7f9a52caefa1eb46f3271ea66b6e0e6953f",
            ),
        },
    ),
}


def _platform() -> tuple[str, str]:
    machine = {"amd64": "x86_64", "aarch64": "arm64"}.get(platform.machine().lower(), platform.machine().lower())
    return platform.system().lower(), machine


def install(name: str) -> Path:
    """Return the path of the pinned tool, after a download when it is not there yet."""
    tool = TOOLS[name]
    here = _platform()
    if here not in tool.archives:
        raise SystemExit(f"{name}: no pinned download for {here[0]} {here[1]}. Add one to TOOLS in {__file__}.")
    label, digest = tool.archives[here]
    # The digest is part of the path, so a changed pin never finds the old file.
    cache = os.environ.get("RUNNER_TEMP") or os.path.join(os.path.expanduser("~"), ".cache")
    target = Path(cache) / "cja_auto_sdr-lint-tools" / f"{name}-{tool.version}-{digest[:16]}" / name
    if os.path.exists(target):
        return target
    with urllib.request.urlopen(tool.url.format(version=tool.version, name=label), timeout=60) as response:  # noqa: S310  # a fixed https address
        archive = response.read()
    if (found := hashlib.sha256(archive).hexdigest()) != digest:
        raise SystemExit(f"{name}: the download has the SHA-256 {found}, but the pin is {digest}.")
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as files:
        member = next(entry for entry in files.getmembers() if Path(entry.name).name == name and entry.isfile())
        content = files.extractfile(member)
        if content is None:
            raise SystemExit(f"{name}: the archive has no readable {member.name}.")
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as staged:
            staged.write(content.read())
    os.chmod(staged.name, 0o755)  # noqa: S103  # a program must be executable
    os.replace(staged.name, target)
    return target


def tracked(*patterns: str) -> list[str]:
    listed = subprocess.run(
        ["git", "ls-files", "-z", *patterns], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", check=True
    )
    return [name for name in listed.stdout.split("\0") if name]


def main(arguments: list[str]) -> int:
    if not arguments or arguments[0] not in TOOLS:
        raise SystemExit(f"usage: lint_tools.py {{{','.join(TOOLS)}}} [arguments]")
    name, *rest = arguments
    command = [str(install(name))]
    if name == "actionlint":
        # Without these, actionlint uses whatever version it finds on the PATH.
        command += [f"-shellcheck={install('shellcheck')}", "-pyflakes="]
        rest = rest or tracked(".github/workflows/*.yml", ".github/workflows/*.yaml")
    else:
        rest = rest or tracked("*.sh")
    return subprocess.run([*command, *rest], cwd=ROOT, check=False).returncode


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
