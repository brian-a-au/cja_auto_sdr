"""scripts/check_dist.py finds a wrong wheel, a wrong source package and an installed tool that does not work."""

from __future__ import annotations

import io
import sys
import tarfile
import zipfile
from pathlib import Path

import pytest
from scripts import check_dist

VERSION = check_dist._version()
INFO = f"cja_auto_sdr-{VERSION}.dist-info/"
COMMANDS = "[console_scripts]\ncja-auto-sdr = cja_auto_sdr.__main__:main\ncja_auto_sdr = cja_auto_sdr.__main__:main\n"


def _packages(folder: Path, *, commands: str = COMMANDS, without: str = "", extra: str = "") -> list[Path]:
    """Build a wheel and a source package that hold the files of git, and change one thing."""
    tracked = check_dist._tracked("src/cja_auto_sdr")
    in_wheel = {name.removeprefix("src/") for name in tracked} | {INFO + name for name in check_dist.WHEEL_METADATA}
    in_sdist = tracked | {"pyproject.toml", "README.md", "LICENSE"} | check_dist.SDIST_EXTRA
    wheel, sdist = folder / "cja_auto_sdr.whl", folder / "cja_auto_sdr.tar.gz"
    with zipfile.ZipFile(wheel, "w") as archive:
        for name in (in_wheel | {extra}) - {without, ""}:
            archive.writestr(name, commands if name.endswith("entry_points.txt") else "")
    with tarfile.open(sdist, "w:gz") as archive:
        for name in (in_sdist | {extra}) - {without, ""}:
            archive.addfile(tarfile.TarInfo(f"cja_auto_sdr-{VERSION}/{name}"), io.BytesIO())
    return [wheel, sdist]


def test_packages_with_the_files_of_git_are_right(tmp_path):
    assert check_dist.check_contents(_packages(tmp_path)) == []


@pytest.mark.parametrize("extra", ["tests/README.md", ".env", "cja_auto_sdr/new_file.py"])
def test_a_file_that_git_does_not_know_is_an_error(tmp_path, extra):
    errors = check_dist.check_contents(_packages(tmp_path, extra=extra))
    assert errors == [f"cja_auto_sdr.{kind}: {extra} must not be in the package" for kind in ("whl", "tar.gz")]


def test_a_missing_file_is_an_error(tmp_path):
    assert check_dist.check_contents(_packages(tmp_path, without="cja_auto_sdr/generator.py")) == [
        "cja_auto_sdr.whl: cja_auto_sdr/generator.py is missing"
    ]
    assert check_dist.check_contents(_packages(tmp_path, without="README.md")) == [
        "cja_auto_sdr.tar.gz: README.md is missing"
    ]


def test_a_missing_command_is_an_error(tmp_path):
    (error,) = check_dist.check_contents(_packages(tmp_path, commands=COMMANDS.replace("cja-auto-sdr = ", "other = ")))
    assert "the commands are" in error


def test_one_package_alone_is_an_error(tmp_path):
    assert "give one wheel and one source package" in check_dist.check_contents(_packages(tmp_path)[:1])


def test_the_smoke_test_refuses_the_checkout():
    """In an editable install, a file that is missing from the wheel is still there."""
    errors = check_dist.check_installed(sys.executable)
    assert any("not the installed package" in error for error in errors)
    assert len(errors) == 1, "the rest of the smoke test must pass in the checkout too:\n" + "\n".join(errors)
