"""Pin which credential the lookup returns for the main combinations of sources.

Since release 3.15.0 the lookup follows Level 3 of the Adobe credentials
standard: one order (rule L3.1), one source gives all four fields (rule L3.2),
and a value in .env is read as written (rule L3.4). These tests pin that result,
so a later change to the lookup cannot change it without a failing test.

Every test runs in a temporary home and working folder with the credential
variables cleared. No test calls Adobe.
"""

from __future__ import annotations

import json
import logging
import os
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

from cja_auto_sdr.api import client as api_client

# The made-up credentials of the shared cases (fixtures.json). None of them is real.
CRED_A = {
    "org_id": "A1B2C3D4E5F6A7B8C9D0E1F2@AdobeOrg",
    "client_id": "aaaa1111bbbb2222cccc3333dddd4444",
    "secret": "fake-secret-A-not-a-credential-0001",
    "scopes": "openid,AdobeID,additional_info.projectedProductContext",
}
CRED_B = {
    "org_id": "B9B8B7B6B5B4B3B2B1B0BABB@AdobeOrg",
    "client_id": "bbbb5555cccc6666dddd7777eeee8888",
    "secret": "fake-secret-B-not-a-credential-0002",
    "scopes": "openid,AdobeID,read_organizations",
}
ENV_NAMES = {"org_id": "ORG_ID", "client_id": "CLIENT_ID", "secret": "SECRET", "scopes": "SCOPES"}
ALL_VARIABLES = ("ORG_ID", "CLIENT_ID", "SECRET", "SCOPES", "SANDBOX", "CJA_PROFILE", "CJA_HOME")


@pytest.fixture
def workdir(tmp_path, monkeypatch):
    """A temporary working folder inside a temporary home, with no credential variable set.

    monkeypatch.delenv records each variable, so a value that a test sets is
    removed again when the test ends.
    """
    home = tmp_path / "home"
    work = home / "projects" / "work"
    work.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    for name in ALL_VARIABLES:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(work)
    return work


def _without(cred: dict[str, str], *fields: str) -> dict[str, str]:
    return {key: value for key, value in cred.items() if key not in fields}


def _set_env(monkeypatch, cred: dict[str, str]) -> None:
    for key, value in cred.items():
        monkeypatch.setenv(ENV_NAMES[key], value)


def _write_dotenv(folder: Path, cred: dict[str, str], extra: dict[str, str] | None = None) -> Path:
    lines = [f"{ENV_NAMES[key]}={value}" for key, value in cred.items()]
    lines += [f"{key}={value}" for key, value in (extra or {}).items()]
    path = folder / ".env"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _write_config(path: Path, cred: dict[str, str]) -> Path:
    path.write_text(json.dumps(cred), encoding="utf-8")
    return path


def _write_profile(name: str, cred: dict[str, str], dotenv: dict[str, str] | None = None) -> Path:
    """Write a profile folder. *dotenv* is a .env file in the folder, which the lookup does not read."""
    folder = Path.home() / ".cja" / "orgs" / name
    folder.mkdir(parents=True)
    if cred:
        _write_config(folder / "config.json", cred)
    if dotenv:
        _write_dotenv(folder, dotenv)
    return folder


def _lookup(profile: str | None = None, config_file: str = "config.json"):
    """Run the real lookup. Returns (success, source text, credential or None)."""
    logger = logging.getLogger("test_credential_lookup_pinned")
    with patch.object(api_client.cjapy, "configure") as configure:
        success, source, credentials = api_client.configure_cjapy(profile, config_file, logger)
    if success:
        configure.assert_called_once()
    return success, source, credentials


class TestTheFlagsFirst:
    def test_profile_flag_beats_every_lower_source(self, workdir, monkeypatch):
        _write_profile("prod", CRED_A)
        _write_profile("other", CRED_B)
        monkeypatch.setenv("CJA_PROFILE", "other")
        _set_env(monkeypatch, CRED_B)
        _write_dotenv(workdir, CRED_B)
        _write_config(workdir / "config.json", CRED_B)

        success, source, credentials = _lookup(profile="prod")

        assert success is True
        assert source == "Profile: prod"
        assert credentials == CRED_A

    def test_config_flag_beats_every_lower_source(self, workdir, monkeypatch):
        _write_profile("other", CRED_B)
        monkeypatch.setenv("CJA_PROFILE", "other")
        _set_env(monkeypatch, CRED_B)
        _write_dotenv(workdir, CRED_B)
        _write_config(workdir / "config.json", CRED_B)
        explicit = _write_config(workdir / "other.json", CRED_A)

        success, source, credentials = _lookup(config_file=str(explicit))

        assert success is True
        assert source == f"Config file: {explicit.resolve()}"
        assert credentials == CRED_A

    def test_profile_flag_and_config_flag_together_fail(self, workdir):
        _write_profile("prod", CRED_A)
        explicit = _write_config(workdir / "other.json", CRED_B)

        success, source, credentials = _lookup(profile="prod", config_file=str(explicit))

        assert success is False
        assert credentials is None
        assert "--profile and --config-file were both given" in source

    def test_a_config_flag_that_names_no_file_fails_with_no_fall_back(self, workdir, monkeypatch):
        _set_env(monkeypatch, CRED_B)

        success, source, credentials = _lookup(config_file="missing.json")

        assert success is False
        assert credentials is None
        assert "missing.json does not exist" in source

    def test_missing_profile_fails_with_no_fall_back(self, workdir, monkeypatch):
        _set_env(monkeypatch, CRED_B)
        _write_config(workdir / "config.json", CRED_B)

        success, source, credentials = _lookup(profile="missing")

        assert success is False
        assert credentials is None
        assert "not found" in source


class TestTheProfileVariableSecond:
    def test_profile_variable_beats_environment_dotenv_and_config_file(self, workdir, monkeypatch):
        _write_profile("prod", CRED_A)
        monkeypatch.setenv("CJA_PROFILE", "prod")
        _set_env(monkeypatch, CRED_B)
        _write_dotenv(workdir, CRED_B)
        _write_config(workdir / "config.json", CRED_B)

        success, source, credentials = _lookup()

        assert success is True
        assert source == "Profile: prod"
        assert credentials == CRED_A

    def test_profile_flag_beats_profile_variable(self, workdir, monkeypatch):
        _write_profile("prod", CRED_A)
        _write_profile("other", CRED_B)
        monkeypatch.setenv("CJA_PROFILE", "other")

        success, source, credentials = _lookup(profile="prod")

        assert success is True
        assert source == "Profile: prod"
        assert credentials == CRED_A


class TestAProfileIsItsConfigJson:
    def test_a_dotenv_beside_config_json_is_not_read(self, workdir):
        _write_profile("prod", CRED_A, dotenv={"org_id": CRED_B["org_id"]})

        success, source, credentials = _lookup(profile="prod")

        assert success is True
        assert source == "Profile: prod"
        assert credentials == CRED_A

    def test_a_profile_with_only_a_dotenv_fails(self, workdir, monkeypatch):
        _write_profile("prod", {}, dotenv=CRED_A)
        _set_env(monkeypatch, CRED_B)

        success, source, credentials = _lookup(profile="prod")

        assert success is False
        assert credentials is None
        assert "--profile-import prod" in source

    def test_profile_without_scopes_fails_with_no_fall_back(self, workdir, monkeypatch):
        _write_profile("prod", _without(CRED_A, "scopes"))
        _set_env(monkeypatch, CRED_B)

        success, source, credentials = _lookup(profile="prod")

        assert success is False
        assert credentials is None
        assert "missing: scopes" in source

    def test_profile_without_secret_fails_with_no_fall_back(self, workdir, monkeypatch):
        _write_profile("prod", _without(CRED_A, "secret"))
        _set_env(monkeypatch, CRED_B)

        success, _source, credentials = _lookup(profile="prod")

        assert success is False
        assert credentials is None


class TestTheEnvironmentThird:
    def test_environment_beats_dotenv_and_default_config_file(self, workdir, monkeypatch):
        _set_env(monkeypatch, CRED_A)
        _write_dotenv(workdir, CRED_B)
        _write_config(workdir / "config.json", CRED_B)

        success, source, credentials = _lookup()

        assert success is True
        assert source == "Environment variables"
        assert credentials == CRED_A

    @pytest.mark.parametrize("omit", [("secret",), ("secret", "scopes"), ("scopes",), ("org_id",)], ids="-".join)
    def test_a_partial_environment_fails_with_no_fall_back(self, workdir, monkeypatch, omit):
        _set_env(monkeypatch, _without(CRED_A, *omit))
        _write_dotenv(workdir, CRED_B)
        _write_config(workdir / "config.json", CRED_B)

        success, source, credentials = _lookup()

        assert success is False
        assert credentials is None
        assert f"missing: {', '.join(ENV_NAMES[name] for name in omit)}" in source

    def test_the_environment_and_dotenv_are_not_mixed(self, workdir, monkeypatch):
        _set_env(monkeypatch, _without(CRED_A, "secret", "scopes"))
        _write_dotenv(workdir, CRED_B)

        success, _source, credentials = _lookup()

        assert success is False
        assert credentials is None

    def test_a_value_of_the_wrong_form_does_not_send_the_lookup_on(self, workdir, monkeypatch):
        _set_env(monkeypatch, {**CRED_A, "client_id": "short"})
        _write_config(workdir / "config.json", CRED_B)

        success, source, credentials = _lookup()

        assert success is True
        assert source == "Environment variables"
        assert credentials == {**CRED_A, "client_id": "short"}

    def test_the_sandbox_variable_alone_is_not_a_source(self, workdir, monkeypatch):
        monkeypatch.setenv("SANDBOX", "dev")
        _write_config(workdir / "config.json", CRED_B)

        success, _source, credentials = _lookup()

        assert success is True
        assert credentials == CRED_B


class TestDotenvFourth:
    """.env in the working folder, read as a source of its own."""

    def test_dotenv_in_working_folder_beats_config_file(self, workdir):
        dotenv_path = _write_dotenv(workdir, CRED_A)
        _write_config(workdir / "config.json", CRED_B)

        success, source, credentials = _lookup()

        assert success is True
        assert source == f".env file: {dotenv_path.resolve()}"
        assert credentials == CRED_A

    def test_dotenv_is_not_put_into_the_environment(self, workdir):
        _write_dotenv(workdir, CRED_A, extra={"LOG_LEVEL": "DEBUG"})

        _lookup()

        for name in ("ORG_ID", "CLIENT_ID", "SECRET", "SCOPES", "LOG_LEVEL"):
            assert name not in os.environ, name

    def test_dotenv_in_a_parent_folder_is_not_read(self, workdir):
        _write_dotenv(workdir.parent, CRED_A)
        _write_config(workdir / "config.json", CRED_B)

        success, source, credentials = _lookup()

        assert success is True
        assert source.startswith("Config file: ")
        assert credentials == CRED_B

    def test_dotenv_cannot_set_the_profile_variable(self, workdir):
        _write_profile("other", CRED_B)
        _write_dotenv(workdir, CRED_A, extra={"CJA_PROFILE": "other"})

        success, source, credentials = _lookup()

        assert success is True
        assert source.startswith(".env file: ")
        assert credentials == CRED_A

    def test_partial_dotenv_fails_with_no_fall_back(self, workdir):
        _write_dotenv(workdir, _without(CRED_A, "org_id"))
        _write_config(workdir / "config.json", CRED_B)

        success, source, credentials = _lookup()

        assert success is False
        assert credentials is None
        assert "missing: ORG_ID" in source

    def test_a_value_is_read_as_written(self, workdir, monkeypatch):
        monkeypatch.setenv("EXTRA_SCOPE", "additional_info.projectedProductContext")
        _write_dotenv(workdir, {**CRED_A, "scopes": "openid,${EXTRA_SCOPE}"})

        success, _source, credentials = _lookup()

        assert success is True
        assert credentials["scopes"] == "openid,${EXTRA_SCOPE}"

    def test_a_name_that_is_not_upper_case_is_not_read(self, workdir):
        _write_dotenv(workdir, _without(CRED_A, "secret"), extra={"secret": CRED_A["secret"]})
        _write_config(workdir / "config.json", CRED_B)

        success, source, credentials = _lookup()

        assert success is False
        assert credentials is None
        assert "missing: SECRET" in source

    def test_dotenv_is_not_read_when_python_dotenv_cannot_be_imported(self, workdir, monkeypatch):
        monkeypatch.setitem(sys.modules, "dotenv", None)
        _write_dotenv(workdir, CRED_A)
        _write_config(workdir / "config.json", CRED_B)

        success, source, credentials = _lookup()

        assert success is True
        assert source.startswith("Config file: ")
        assert credentials == CRED_B


class TestConfigFileLast:
    def test_default_config_file_alone(self, workdir):
        _write_config(workdir / "config.json", CRED_A)

        success, source, credentials = _lookup()

        assert success is True
        assert source == f"Config file: {(workdir / 'config.json').resolve()}"
        assert credentials == CRED_A

    def test_explicit_config_file_alone(self, workdir):
        explicit = _write_config(workdir / "other.json", CRED_A)
        _write_config(workdir / "config.json", CRED_B)

        success, source, credentials = _lookup(config_file=str(explicit))

        assert success is True
        assert source == f"Config file: {explicit.resolve()}"
        assert credentials == CRED_A

    def test_config_file_without_scopes_fails(self, workdir):
        _write_config(workdir / "config.json", _without(CRED_A, "scopes"))

        success, source, credentials = _lookup()

        assert success is False
        assert credentials is None
        assert "missing: scopes" in source

    def test_config_file_without_secret_fails(self, workdir):
        _write_config(workdir / "config.json", _without(CRED_A, "secret"))

        success, _source, credentials = _lookup()

        assert success is False
        assert credentials is None

    def test_nothing_set_fails(self, workdir):
        success, source, credentials = _lookup()

        assert success is False
        assert credentials is None
        assert "No source gave a credential" in source
