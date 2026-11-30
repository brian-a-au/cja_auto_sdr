"""Tests for the work on the Adobe credentials standard, version 1.

They cover the client ID mask, the notice and warning lines, the file modes,
the sign-in request, the config check (``--show-config``) and the live test
(``--profile-test``). Every test runs in a temporary home and working folder.
No test calls Adobe.
"""

from __future__ import annotations

import json
import logging
import os
import stat
import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import cjapy
import pytest
import requests

from cja_auto_sdr import generator
from cja_auto_sdr.api import client as api_client
from cja_auto_sdr.api import sign_in
from cja_auto_sdr.cli.commands import show_config as show_config_module
from cja_auto_sdr.cli.commands.show_config import build_config_check, render_config_check
from cja_auto_sdr.core import credential_notices, profiles
from cja_auto_sdr.core.credential_notices import (
    DotenvSnapshot,
    dotenv_snapshot,
    emit_notice,
    emit_warning,
    environment_field_origins,
    make_private_dirs,
    mask_client_id,
    note_file_keys,
    readable_by_others,
    record_dotenv_load,
    reset_credential_notice_state,
    warn_if_readable_by_others,
)
from cja_auto_sdr.core.credentials import CredentialResolver, dotenv_and_config_differ
from tests.test_standard_cases import assert_matches_schema, assert_no_secret_in, run_cli, stub_cjapy_client

CRED_A = {
    "org_id": "A1B2C3D4E5F6A7B8C9D0E1F2@AdobeOrg",
    "client_id": "aaaa1111bbbb2222cccc3333dddd4444",
    "secret": "Zq7Kx-Vw3Jy-Qp9Mz-Hv6Rk-A01",
    "scopes": "openid,AdobeID,additional_info.projectedProductContext",
}
CRED_B = {
    "org_id": "B9B8B7B6B5B4B3B2B1B0BABB@AdobeOrg",
    "client_id": "bbbb5555cccc6666dddd7777eeee8888",
    "secret": "Yk4Rw-Xq8Lv-Jz2Np-Gm5Tc-B02",
    "scopes": "openid,AdobeID,read_organizations",
}
ENV_NAMES = {"org_id": "ORG_ID", "client_id": "CLIENT_ID", "secret": "SECRET", "scopes": "SCOPES"}
posix_only = pytest.mark.skipif(os.name == "nt", reason="File modes do not describe access on Windows")


@pytest.fixture
def workdir(tmp_path, monkeypatch):
    """A temporary working folder inside a temporary home."""
    home = tmp_path / "home"
    work = home / "projects" / "work"
    work.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.chdir(work)
    return work


def _without(cred: dict[str, str], *fields: str) -> dict[str, str]:
    return {key: value for key, value in cred.items() if key not in fields}


def _set_env(monkeypatch, cred: dict[str, str]) -> None:
    for key, value in cred.items():
        monkeypatch.setenv(ENV_NAMES[key], value)


def _write_private(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    path.chmod(0o600)
    return path


def _write_config(path: Path, payload: dict) -> Path:
    return _write_private(path, json.dumps(payload))


def _write_dotenv(folder: Path, cred: dict[str, str], extra: str = "") -> Path:
    lines = [f"{ENV_NAMES[key]}={value}" for key, value in cred.items()]
    return _write_private(folder / ".env", "\n".join(lines) + "\n" + extra)


def _profile_folder(name: str) -> Path:
    return Path.home() / ".cja" / "orgs" / name


def _lookup(profile: str | None = None, config_file: str = "config.json"):
    with patch.object(api_client.cjapy, "configure"):
        return api_client.configure_cjapy(profile, config_file, logging.getLogger("test_credentials_standard"))


def _codes(items: list[dict]) -> list[str]:
    return [item["code"] for item in items]


# ==================== THE CLIENT ID MASK ====================


class TestMaskClientId:
    @pytest.mark.parametrize(
        ("client_id", "shown"),
        [
            ("aaaa1111bbbb2222cccc3333dddd4444", "aaaa****4444"),
            ("abcdefghi", "abcd****fghi"),
            ("abcdefgh", "****"),
            ("a", "****"),
            ("", "****"),
            (None, "****"),
            (12345678901234, "****"),
        ],
    )
    def test_mask(self, client_id, shown):
        assert mask_client_id(client_id) == shown

    def test_every_command_shows_the_client_id_the_same_way(self, workdir, capsys):
        _write_config(_profile_folder("prod") / "config.json", CRED_A)
        _write_config(workdir / "config.json", CRED_A)

        assert profiles.show_profile("prod") is True
        assert generator.show_config_status("config.json") is True
        assert generator.show_config("config.json") is True
        output = capsys.readouterr().out

        assert output.count("aaaa****4444") == 3
        assert CRED_A["client_id"] not in output
        assert "aaaa" + "*" * 24 not in output

    def test_config_json_shows_the_fixed_mask(self, workdir, capsys):
        _write_config(workdir / "config.json", CRED_A)

        assert generator.show_config_status("config.json", output_json=True) is True
        status = json.loads(capsys.readouterr().out)

        assert status["credentials"]["client_id"]["value"] == "aaaa****4444"
        assert status["credentials"]["secret"]["value"] == "****"
        assert set(status) == {"source", "source_type", "profile", "config_file", "credentials", "valid"}

    def test_mask_sensitive_value_keeps_its_behaviour(self):
        assert profiles.mask_sensitive_value("abcdefghijkl") == "abcd****ijkl"
        assert profiles.mask_sensitive_value("abcdefghijklmnop") == "abcd********mnop"
        assert profiles.mask_sensitive_value("short") == "*****"
        assert profiles.mask_sensitive_value("") == "(empty)"


# ==================== NOTICE AND WARNING LINES ====================


class TestMessageLines:
    def test_a_notice_is_one_line_on_stderr_and_is_shown_once(self, capsys):
        assert emit_notice("mixed_sources", "The message.") is True
        assert emit_notice("mixed_sources", "The message.") is False

        captured = capsys.readouterr()
        assert captured.out == ""
        assert captured.err == "Notice [mixed_sources]: The message.\n"

    def test_a_different_key_is_shown_again(self, capsys):
        assert emit_warning("upper_case_key", "First.", dedupe_key="a") is True
        assert emit_warning("upper_case_key", "Second.", dedupe_key="b") is True
        assert emit_warning("upper_case_key", "Third.", dedupe_key="a") is False

        assert capsys.readouterr().err == "Warning [upper_case_key]: First.\nWarning [upper_case_key]: Second.\n"

    def test_child_processes_inherit_the_lines_already_shown(self):
        emit_notice("mixed_sources", "The message.")

        assert os.environ[credential_notices.SHOWN_MESSAGES_VARIABLE]

    def test_a_new_run_does_not_inherit_the_lines_of_another_run(self, workdir, monkeypatch, capsys):
        # The record is an environment variable, so a run that is started by another run
        # of the tool inherits it. main() starts with an empty record.
        _write_private(workdir / "config.json", json.dumps({**CRED_A, "ORG_ID": "x"}))
        _code, _out, first = run_cli(["--show-config"], capsys)
        assert "Warning [upper_case_key]" in first
        inherited = os.environ[credential_notices.SHOWN_MESSAGES_VARIABLE]

        monkeypatch.setenv(credential_notices.SHOWN_MESSAGES_VARIABLE, inherited)
        _code, _out, second = run_cli(["--show-config"], capsys)

        assert "Warning [upper_case_key]" in second

    def test_reset_forgets_the_lines_and_the_dotenv_record(self, capsys):
        emit_notice("mixed_sources", "The message.")
        record_dotenv_load("/x/.env", {"ORG_ID"})

        reset_credential_notice_state()

        assert credential_notices._dotenv_record is None
        assert emit_notice("mixed_sources", "The message.") is True


# ==================== THE LINES AS JSON LOG RECORDS ====================


def _records(err: str) -> list[dict]:
    """Read stderr as JSON lines. A line that is not JSON fails the test."""
    return [json.loads(line) for line in err.splitlines() if line.strip()]


def _notice_records(err: str) -> list[dict]:
    return [record for record in _records(err) if record.get("logger") == credential_notices.NOTICE_LOGGER_NAME]


@pytest.mark.usefixtures("clean_root_logging")
class TestLinesAsJsonLogRecords:
    """With JSON log output, a notice or a warning is a JSON log record on stderr."""

    @pytest.fixture
    def setup_with_two_lines(self, workdir):
        # An upper case key gives a warning, and the two files give a notice.
        _write_config(workdir / "config.json", {**CRED_B, "ORG_ID": "x"})
        _write_dotenv(workdir, CRED_A)
        return workdir

    @pytest.mark.parametrize("flags", [["--agent-mode"], ["--log-format", "json"]], ids=["agent-mode", "log-format"])
    def test_each_line_is_a_json_log_record_on_stderr(self, setup_with_two_lines, capsys, flags):
        code, out, err = run_cli(["--show-config", "--format", "json", *flags], capsys)

        assert code == 0
        assert "Warning [" not in err
        assert "Notice [" not in err
        records = _notice_records(err)
        assert [record["code"] for record in records] == ["upper_case_key"]
        record = records[0]
        assert record["level"] == "WARNING"
        assert record["kind"] == "warning"
        assert record["message"].endswith("Rename it to org_id.")
        assert "timestamp" in record
        # stdout holds the report and nothing else.
        report = json.loads(out)
        assert_matches_schema(report, "config-check-v1")
        assert [notice["code"] for notice in report["notices"]] == ["dotenv_and_config_differ"]

    def test_a_notice_of_a_lookup_is_a_record_with_its_code(self, setup_with_two_lines, monkeypatch, capsys):
        credential_notices.set_json_log_lines(True)

        _lookup()

        # The lookup also writes its own log records through the test's logger. Where they
        # go depends on the handlers that are set up, so only the JSON lines are read here.
        json_lines = "\n".join(line for line in capsys.readouterr().err.splitlines() if line.startswith("{"))
        by_code = {record["code"]: record for record in _notice_records(json_lines)}
        # The .env file wins, so the lookup does not read the config file for its keys.
        assert set(by_code) == {"dotenv_and_config_differ"}
        assert by_code["dotenv_and_config_differ"]["kind"] == "notice"
        assert by_code["dotenv_and_config_differ"]["level"] == "WARNING"

    def test_the_plain_lines_stay_as_they_are_without_json_logs(self, setup_with_two_lines, capsys):
        _code, out, err = run_cli(["--show-config", "--format", "json"], capsys)

        lines = err.splitlines()
        assert len(lines) == 1
        assert lines[0].startswith("Warning [upper_case_key]: ")
        assert lines[0].endswith("Rename it to org_id.")
        assert json.loads(out)["ok"] is True

    def test_an_explicit_text_log_format_keeps_the_plain_lines_in_agent_mode(self, setup_with_two_lines, capsys):
        _code, _out, err = run_cli(["--show-config", "--agent-mode", "--log-format", "text"], capsys)

        assert err.startswith("Warning [upper_case_key]: ")

    @posix_only
    def test_the_live_test_keeps_stdout_clean(self, workdir, capsys):
        path = _write_config(_profile_folder("prod") / "config.json", CRED_A)
        path.chmod(0o644)
        cja = MagicMock()
        cja.getDataViews.return_value = [{"id": "dv_1"}]
        with (
            patch.object(sign_in, "post_token_request", lambda _fields: (200, {"access_token": "stub-token"})),
            patch("cja_auto_sdr.generator.cjapy") as cjapy_module,
            patch("cja_auto_sdr.generator._config_from_env"),
        ):
            cjapy_module.CJA.return_value = cja
            code, out, err = run_cli(["--profile-test", "prod", "--agent-mode"], capsys)

        assert code == 0
        assert_matches_schema(json.loads(out), "live-test-v1")
        assert [record["code"] for record in _notice_records(err)] == ["file_readable_by_others"]
        assert "Warning [" not in err

    def test_a_record_is_shown_once(self, capsys):
        credential_notices.set_json_log_lines(True)

        assert emit_notice("mixed_sources", "The message.") is True
        assert emit_notice("mixed_sources", "The message.") is False

        captured = capsys.readouterr()
        assert captured.out == ""
        assert [record["message"] for record in _records(captured.err)] == ["The message."]

    def test_a_worker_process_inherits_the_format_and_the_lines_already_shown(self):
        credential_notices.set_json_log_lines(True)
        emit_notice("mixed_sources", "Shown by the main process.")
        script = (
            "from cja_auto_sdr.core.credential_notices import emit_notice\n"
            "emit_notice('mixed_sources', 'Shown by the main process.')\n"
            "emit_notice('mixed_sources', 'Shown by the worker.')\n"
        )

        # A worker does not run main(), so it has only the environment that it inherited.
        worker = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, check=True)

        assert worker.stdout == ""
        records = _records(worker.stderr)
        assert [record["message"] for record in records] == ["Shown by the worker."]
        assert records[0]["code"] == "mixed_sources"

    def test_the_log_level_does_not_hide_a_record(self, setup_with_two_lines, capsys):
        _code, _out, err = run_cli(["--show-config", "--agent-mode", "--log-level", "CRITICAL"], capsys)

        assert [record["code"] for record in _notice_records(err)] == ["upper_case_key"]

    @pytest.mark.parametrize(
        ("argv", "log_format_variable", "as_json"),
        [
            (["--agent-mode"], None, True),
            (["--log-format", "json"], None, True),
            (["--log-format=json"], None, True),
            (["--agent-mode", "--log-format", "text"], None, False),
            ([], "json", True),
            ([], None, False),
        ],
    )
    def test_a_line_that_comes_before_the_options_are_read(
        self, monkeypatch, capsys, argv, log_format_variable, as_json
    ):
        # No one has called set_json_log_lines yet. The line must not be lost, and in
        # agent mode it must not be plain text, so the command line is read directly.
        monkeypatch.setattr(sys, "argv", ["cja_auto_sdr", *argv])
        if log_format_variable:
            monkeypatch.setenv("LOG_FORMAT", log_format_variable)
        else:
            monkeypatch.delenv("LOG_FORMAT", raising=False)

        emit_warning("upper_case_key", "An early line.")

        err = capsys.readouterr().err
        if as_json:
            assert _records(err)[0]["message"] == "An early line."
        else:
            assert err == "Warning [upper_case_key]: An early line.\n"

    def test_the_redaction_filter_leaves_every_message_whole(self, workdir, capsys):
        from cja_auto_sdr.cli.commands.show_config import profile_and_config_message
        from cja_auto_sdr.core.credentials import (
            dotenv_and_config_message,
            mixed_environment_message,
            partial_environment_message,
        )

        origins = {"org_id": "environment", "client_id": "environment", "secret": "dotenv", "scopes": "dotenv"}
        messages = {
            "partial_source_skipped": partial_environment_message(
                ["secret", "scopes"], next_source="reads the config file"
            ),
            "mixed_sources": mixed_environment_message(origins, str(workdir / ".env")),
            "dotenv_and_config_differ": dotenv_and_config_message(
                str(workdir / ".env"), "config.json", "the config file"
            ),
            "profile_and_config_both_given": profile_and_config_message("prod", profile_from_flag=True),
            "file_readable_by_others": "Other users of this computer can read the credential file /x/secret.json.",
            "upper_case_key": "/x/config.json holds the key SECRET. File keys are lower case. Rename it to secret.",
        }
        credential_notices.set_json_log_lines(True)

        for code, message in messages.items():
            emit_notice(code, message)

        err = capsys.readouterr().err
        assert "[REDACTED]" not in err
        assert {record["code"]: record["message"] for record in _records(err)} == messages

    @posix_only
    def test_no_value_of_the_secret_or_the_full_client_id_is_in_a_record(self, workdir, monkeypatch, capsys):
        _write_config(workdir / "config.json", {**CRED_B, "SECRET": CRED_B["secret"]}).chmod(0o644)
        _write_dotenv(workdir, _without(CRED_A, "scopes"))
        monkeypatch.setenv("CJA_PROFILE", "prod")
        _write_config(_profile_folder("prod") / "config.json", _without(CRED_A, "secret"))
        _write_private(_profile_folder("prod") / ".env", f"SECRET={CRED_A['secret']}\n")

        _code, out, err = run_cli(["--show-config", "--config", "config.json", "--agent-mode"], capsys)

        assert _notice_records(err)
        assert_no_secret_in(out + err, [CRED_A["secret"], CRED_B["secret"]])
        assert CRED_A["client_id"] not in err
        assert CRED_B["client_id"] not in err


# ==================== FILE AND FOLDER MODES ====================


@posix_only
class TestFileModes:
    def test_a_file_that_the_group_can_read_gives_one_warning(self, tmp_path, capsys):
        path = tmp_path / "config.json"
        path.write_text("{}")
        path.chmod(0o640)

        assert warn_if_readable_by_others(path) is True
        assert warn_if_readable_by_others(path) is True

        err = capsys.readouterr().err
        assert err.count("Warning [file_readable_by_others]") == 1
        assert f"chmod 600 {path}" in err

    def test_a_private_file_gives_no_warning(self, tmp_path, capsys):
        path = tmp_path / "config.json"
        path.write_text("{}")
        path.chmod(0o600)

        assert warn_if_readable_by_others(path) is False
        assert capsys.readouterr().err == ""

    def test_the_target_of_a_symlink_is_checked(self, tmp_path):
        target = tmp_path / "real.json"
        target.write_text("{}")
        target.chmod(0o644)
        link = tmp_path / "config.json"
        link.symlink_to(target)

        assert readable_by_others(link) is True

    def test_a_missing_file_gives_no_warning(self, tmp_path):
        assert readable_by_others(tmp_path / "missing.json") is False

    def test_the_check_is_skipped_on_windows(self, tmp_path, monkeypatch):
        path = tmp_path / "config.json"
        path.write_text("{}")
        path.chmod(0o644)
        monkeypatch.setattr(credential_notices, "_file_modes_apply", lambda: False)

        assert readable_by_others(path) is False

    def test_new_folders_are_private_and_existing_folders_keep_their_mode(self, tmp_path):
        existing = tmp_path / "existing"
        existing.mkdir()
        existing.chmod(0o755)

        make_private_dirs(existing / "orgs" / "prod")

        assert stat.S_IMODE(existing.stat().st_mode) == 0o755
        assert stat.S_IMODE((existing / "orgs").stat().st_mode) == 0o700
        assert stat.S_IMODE((existing / "orgs" / "prod").stat().st_mode) == 0o700

    @posix_only
    def test_a_new_folder_is_private_from_the_moment_it_exists(self, tmp_path):
        seen = []
        real_mkdir = os.mkdir

        def _mkdir(path, mode=0o777):
            real_mkdir(path, mode)
            seen.append(stat.S_IMODE(os.stat(path).st_mode))

        before = os.umask(0o022)
        try:
            with patch.object(credential_notices.os, "mkdir", side_effect=_mkdir):
                make_private_dirs(tmp_path / "orgs" / "prod")
        finally:
            os.umask(before)

        assert seen == [0o700, 0o700]

    @posix_only
    def test_a_folder_that_another_process_made_first_keeps_its_mode(self, tmp_path):
        real_mkdir = os.mkdir

        def _mkdir(path, mode=0o777):
            # Another process makes the folder between the look and the mkdir call.
            if not os.path.exists(path):
                real_mkdir(path, 0o755)
            real_mkdir(path, mode)

        before = os.umask(0o022)
        try:
            with patch.object(credential_notices.os, "mkdir", side_effect=_mkdir):
                make_private_dirs(tmp_path / "orgs")
        finally:
            os.umask(before)

        assert stat.S_IMODE((tmp_path / "orgs").stat().st_mode) == 0o755

    def test_a_file_in_the_place_of_the_folder_is_an_error(self, tmp_path):
        (tmp_path / "prod").write_text("x")

        with pytest.raises(FileExistsError):
            make_private_dirs(tmp_path / "prod")

    def test_no_mode_is_set_on_windows(self, tmp_path, monkeypatch):
        monkeypatch.setattr(credential_notices, "_file_modes_apply", lambda: False)
        with patch.object(credential_notices.os, "chmod") as chmod:
            make_private_dirs(tmp_path / "orgs" / "prod")

        chmod.assert_not_called()
        assert (tmp_path / "orgs" / "prod").is_dir()

    def test_a_folder_that_exists_is_left_alone(self, tmp_path):
        folder = tmp_path / "prod"
        folder.mkdir()
        folder.chmod(0o755)

        make_private_dirs(folder)

        assert stat.S_IMODE(folder.stat().st_mode) == 0o755

    def test_profile_import_creates_private_folders_and_a_private_file(self, workdir, capsys):
        source = _write_config(workdir / "import.json", CRED_A)

        assert profiles.import_profile_non_interactive("prod", source) is True

        folder = _profile_folder("prod")
        assert stat.S_IMODE(folder.stat().st_mode) == 0o700
        assert stat.S_IMODE(folder.parent.stat().st_mode) == 0o700
        assert stat.S_IMODE((folder / "config.json").stat().st_mode) == 0o600

    def test_profile_add_creates_a_private_folder(self, workdir, capsys):
        answers = iter([CRED_A["org_id"], CRED_A["client_id"], CRED_A["scopes"]])
        with (
            patch("builtins.input", lambda _prompt="": next(answers)),
            patch("getpass.getpass", return_value=CRED_A["secret"]),
        ):
            assert profiles.add_profile_interactive("prod") is True

        assert stat.S_IMODE(_profile_folder("prod").stat().st_mode) == 0o700
        assert CRED_A["secret"] not in capsys.readouterr().out

    def test_a_readable_profile_file_warns_during_a_real_lookup(self, workdir, capsys):
        path = _write_config(_profile_folder("prod") / "config.json", CRED_A)
        path.chmod(0o644)

        success, _source, _credentials = _lookup(profile="prod")

        assert success is True
        assert capsys.readouterr().err.count("Warning [file_readable_by_others]") == 1

    def test_a_readable_config_file_warns_during_a_real_lookup(self, workdir, capsys):
        _write_config(workdir / "config.json", CRED_A).chmod(0o644)

        success, _source, _credentials = _lookup()

        assert success is True
        assert capsys.readouterr().err.count("Warning [file_readable_by_others]") == 1

    def test_a_readable_profile_dotenv_warns(self, workdir, capsys):
        _write_dotenv(_profile_folder("prod"), CRED_A).chmod(0o644)

        success, _source, _credentials = _lookup(profile="prod")

        assert success is True
        assert capsys.readouterr().err.count("Warning [file_readable_by_others]") == 1


# ==================== PROFILE NAMES ====================


class TestProfileNames:
    @pytest.mark.parametrize("name", ["prod2", "client-a.eu_west", "a.b", "a" * 64])
    def test_valid(self, name):
        assert profiles.validate_profile_name(name) == (True, None)

    @pytest.mark.parametrize("name", ["", "..", ".hidden", "../other", "a/b", "a\\b", "my profile", "a" * 65])
    def test_invalid(self, name):
        assert profiles.validate_profile_name(name)[0] is False

    def test_a_name_with_a_dot_can_be_used(self, workdir):
        _write_config(_profile_folder("client-a.eu_west") / "config.json", CRED_A)

        success, source, credentials = _lookup(profile="client-a.eu_west")

        assert success is True
        assert source == "Profile: client-a.eu_west"
        assert credentials == CRED_A


# ==================== FILE KEYS ====================


class TestFileKeys:
    def test_an_unknown_key_gives_one_debug_line_that_names_it(self, tmp_path, caplog, capsys):
        with caplog.at_level(logging.DEBUG):
            note_file_keys({**CRED_A, "note": "x"}, tmp_path / "config.json", logging.getLogger("keys"))

        lines = [record.getMessage() for record in caplog.records]
        assert lines == [f"Ignoring unknown key 'note' in {tmp_path / 'config.json'}"]
        assert capsys.readouterr().err == ""

    def test_an_upper_case_key_gives_a_warning(self, tmp_path, caplog, capsys):
        path = tmp_path / "config.json"
        with caplog.at_level(logging.DEBUG):
            note_file_keys({"ORG_ID": "x", "Client_Id": "y", 7: "z"}, path, logging.getLogger("keys"))

        err = capsys.readouterr().err
        assert err.count("Warning [upper_case_key]") == 2
        assert "holds the key ORG_ID" in err
        assert "Rename it to org_id." in err
        assert "Rename it to client_id." in err
        assert len(caplog.records) == 3

    def test_a_real_lookup_reports_the_keys_of_the_config_file(self, workdir, caplog, capsys):
        _write_config(workdir / "config.json", {**CRED_A, "note": "x", "SANDBOX": "dev"})

        with caplog.at_level(logging.DEBUG):
            success, _source, credentials = _lookup()

        assert success is True
        assert credentials == CRED_A
        assert any("Ignoring unknown key 'note'" in record.getMessage() for record in caplog.records)
        assert "Warning [upper_case_key]" in capsys.readouterr().err

    def test_a_real_lookup_reports_the_keys_of_a_profile(self, workdir, caplog, capsys):
        _write_config(_profile_folder("prod") / "config.json", {**CRED_A, "note": "x", "SCOPES": "openid"})

        with caplog.at_level(logging.DEBUG):
            success, _source, _credentials = _lookup(profile="prod")

        assert success is True
        assert any("Ignoring unknown key 'note'" in record.getMessage() for record in caplog.records)
        assert "holds the key SCOPES" in capsys.readouterr().err


# ==================== THE .ENV RECORD ====================


class TestDotenvRecord:
    def test_the_bootstrap_records_the_file_and_the_variables_it_set(self, workdir, monkeypatch):
        monkeypatch.setenv("ORG_ID", CRED_B["org_id"])
        path = _write_dotenv(workdir, CRED_A)

        api_client._bootstrap_dotenv(logging.getLogger("dotenv"))
        snapshot = dotenv_snapshot()

        assert Path(snapshot.path) == path
        assert snapshot.loaded_names == frozenset({"CLIENT_ID", "SECRET", "SCOPES"})
        assert snapshot.credential_fields() == ["org_id", "client_id", "secret", "scopes"]
        assert environment_field_origins(snapshot) == {
            "org_id": "environment",
            "client_id": "dotenv",
            "secret": "dotenv",
            "scopes": "dotenv",
        }

    def test_a_second_bootstrap_keeps_the_first_record(self, workdir):
        _write_dotenv(workdir, CRED_A)

        api_client._bootstrap_dotenv(logging.getLogger("dotenv"))
        api_client._bootstrap_dotenv(logging.getLogger("dotenv"))

        assert dotenv_snapshot().loaded_names == frozenset({"ORG_ID", "CLIENT_ID", "SECRET", "SCOPES"})

    def test_a_new_file_replaces_the_record(self):
        record_dotenv_load("/a/.env", {"ORG_ID"})
        record_dotenv_load("/b/.env", {"SECRET"})

        assert credential_notices._dotenv_record == ("/b/.env", frozenset({"SECRET"}))

    def test_without_a_record_the_values_are_compared(self, workdir, monkeypatch):
        # A worker process inherits the environment and has no record of its own.
        _write_dotenv(workdir, CRED_A)
        _set_env(monkeypatch, {**CRED_A, "org_id": CRED_B["org_id"]})

        snapshot = dotenv_snapshot()

        assert snapshot.loaded_names is None
        assert snapshot.supplied("SECRET") is True
        assert snapshot.supplied("ORG_ID") is False
        assert snapshot.supplied("SANDBOX") is False

    def test_no_file_gives_an_empty_snapshot(self, workdir):
        assert dotenv_snapshot() == DotenvSnapshot()
        assert environment_field_origins() == {}

    def test_a_disabled_python_dotenv_gives_an_empty_snapshot(self, workdir, monkeypatch):
        _write_dotenv(workdir, CRED_A)
        monkeypatch.setenv("PYTHON_DOTENV_DISABLED", "1")

        assert dotenv_snapshot() == DotenvSnapshot()

    def test_a_disabled_python_dotenv_gives_an_empty_snapshot_after_the_bootstrap(self, workdir, monkeypatch):
        _write_dotenv(workdir, CRED_A)
        monkeypatch.setenv("PYTHON_DOTENV_DISABLED", "1")

        api_client._bootstrap_dotenv(logging.getLogger("dotenv"))

        assert credential_notices._dotenv_record is None
        assert dotenv_snapshot() == DotenvSnapshot()

    def test_a_disabled_python_dotenv_hides_an_earlier_record(self, workdir, monkeypatch):
        record_dotenv_load(str(_write_dotenv(workdir, CRED_A)), set())
        monkeypatch.setenv("PYTHON_DOTENV_DISABLED", "true")

        assert dotenv_snapshot() == DotenvSnapshot()

    def test_a_worker_process_knows_what_the_file_set_in_the_main_process(self, workdir, monkeypatch):
        monkeypatch.setenv("ORG_ID", CRED_B["org_id"])
        _write_dotenv(workdir, CRED_A)
        api_client._bootstrap_dotenv(logging.getLogger("dotenv"))
        in_main_process = environment_field_origins()

        # A worker process inherits the environment and starts with no record of its own.
        # Its load of the file sets nothing, because every variable is already set.
        monkeypatch.setattr(credential_notices, "_dotenv_record", None)
        api_client._bootstrap_dotenv(logging.getLogger("dotenv"))

        assert dotenv_snapshot().loaded_names == frozenset({"CLIENT_ID", "SECRET", "SCOPES"})
        assert environment_field_origins() == in_main_process
        assert in_main_process["org_id"] == "environment"
        assert in_main_process["secret"] == "dotenv"

    def test_a_worker_process_shows_no_second_differ_notice(self, workdir, monkeypatch, capsys):
        _write_dotenv(workdir, CRED_A)
        _write_config(workdir / "config.json", CRED_B)
        _lookup()
        assert capsys.readouterr().err.count("Notice [dotenv_and_config_differ]") == 1

        monkeypatch.setattr(credential_notices, "_dotenv_record", None)
        _lookup()

        assert capsys.readouterr().err == ""

    @pytest.mark.parametrize("inherited", ["not json", "[1, 2]", '["/a/.env", "ORG_ID"]', '{"a": 1}'])
    def test_an_inherited_record_that_cannot_be_read_is_ignored(self, monkeypatch, inherited):
        monkeypatch.setenv(credential_notices.DOTENV_RECORD_VARIABLE, inherited)

        record_dotenv_load("/a/.env", {"SECRET"})

        assert credential_notices._dotenv_record == ("/a/.env", frozenset({"SECRET"}))

    def test_the_record_of_another_file_is_not_inherited(self, monkeypatch):
        monkeypatch.setenv(credential_notices.DOTENV_RECORD_VARIABLE, json.dumps(["/a/.env", ["ORG_ID"]]))

        record_dotenv_load("/b/.env", {"SECRET"})

        assert credential_notices._dotenv_record == ("/b/.env", frozenset({"SECRET"}))

    def test_a_new_run_forgets_the_inherited_record(self, monkeypatch):
        monkeypatch.setenv(credential_notices.DOTENV_RECORD_VARIABLE, json.dumps(["/a/.env", ["ORG_ID"]]))

        credential_notices.forget_shown_messages()

        assert credential_notices.DOTENV_RECORD_VARIABLE not in os.environ

    def test_a_missing_python_dotenv_gives_an_empty_snapshot(self, workdir, monkeypatch):
        _write_dotenv(workdir, CRED_A)
        monkeypatch.setitem(sys.modules, "dotenv", None)

        assert dotenv_snapshot() == DotenvSnapshot()

    def test_a_file_that_cannot_be_read_gives_an_empty_snapshot(self, workdir):
        record_dotenv_load(str(workdir / ".env"), set())
        with patch("dotenv.dotenv_values", side_effect=OSError("no access")):
            assert dotenv_snapshot() == DotenvSnapshot()

    def test_python_dotenv_is_a_required_dependency(self):
        import importlib.metadata

        requirements = importlib.metadata.requires("cja-auto-sdr") or []
        required = [item for item in requirements if item.startswith("python-dotenv") and "extra ==" not in item]
        in_extras = [item for item in requirements if item.startswith("python-dotenv") and "extra ==" in item]

        assert required
        assert any('extra == "env"' in item or "extra == 'env'" in item for item in in_extras)
        assert any('extra == "full"' in item or "extra == 'full'" in item for item in in_extras)


# ==================== NOTICES OF A REAL LOOKUP ====================


class TestLookupNotices:
    def test_a_partial_environment_is_skipped_with_the_missing_names(self, workdir, monkeypatch, capsys):
        _set_env(monkeypatch, _without(CRED_A, "secret", "scopes"))
        _write_config(workdir / "config.json", CRED_B)

        success, source, credentials = _lookup()

        assert success is True
        assert source.startswith("Config file: ")
        assert credentials == CRED_B
        captured = capsys.readouterr()
        assert captured.out == ""
        assert captured.err.count("Notice [partial_source_skipped]") == 1
        assert "Missing: SECRET, SCOPES." in captured.err
        assert "reads the config file" in captured.err
        assert "Release 3.15 will stop with an error instead." in captured.err

    def test_the_notice_is_shown_once_for_several_lookups(self, workdir, monkeypatch, capsys):
        _set_env(monkeypatch, _without(CRED_A, "secret"))
        _write_config(workdir / "config.json", CRED_B)

        _lookup()
        _lookup()

        assert capsys.readouterr().err.count("Notice [partial_source_skipped]") == 1

    def test_only_the_sandbox_variable_gives_no_notice(self, workdir, monkeypatch, capsys):
        monkeypatch.setenv("SANDBOX", "dev")
        _write_config(workdir / "config.json", CRED_B)

        success, _source, credentials = _lookup()

        assert success is True
        assert credentials == CRED_B
        assert "Notice [" not in capsys.readouterr().err

    def test_a_complete_environment_with_a_bad_value_gives_no_partial_notice(self, workdir, monkeypatch, capsys):
        _set_env(monkeypatch, {**CRED_A, "client_id": "short"})
        _write_config(workdir / "config.json", CRED_B)

        success, _source, credentials = _lookup()

        assert success is True
        assert credentials == CRED_B
        assert "Notice [partial_source_skipped]" not in capsys.readouterr().err

    def test_environment_mixed_with_dotenv_gives_a_notice(self, workdir, monkeypatch, capsys):
        _set_env(monkeypatch, _without(CRED_A, "secret", "scopes"))
        dotenv_path = _write_dotenv(workdir, _without(CRED_B, "org_id", "client_id"))

        success, source, credentials = _lookup()

        assert success is True
        assert source == "Environment variables"
        assert credentials == {**CRED_A, "secret": CRED_B["secret"], "scopes": CRED_B["scopes"]}
        err = capsys.readouterr().err
        assert err.count("Notice [mixed_sources]") == 1
        assert "(ORG_ID, CLIENT_ID)" in err
        assert f"{dotenv_path} (SECRET, SCOPES)" in err
        assert CRED_B["secret"] not in err

    def test_a_profile_that_mixes_its_two_files_gives_a_notice(self, workdir, capsys):
        folder = _profile_folder("prod")
        _write_config(folder / "config.json", CRED_A)
        _write_private(folder / ".env", f"ORG_ID={CRED_B['org_id']}\n")

        success, _source, credentials = _lookup(profile="prod")

        assert success is True
        assert credentials == {**CRED_A, "org_id": CRED_B["org_id"]}
        err = capsys.readouterr().err
        assert err.count("Notice [mixed_sources]") == 1
        assert "config.json (client_id, secret, scopes) with .env (org_id)" in err

    def test_a_profile_dotenv_that_holds_all_four_fields_gives_no_notice(self, workdir, capsys):
        folder = _profile_folder("prod")
        _write_config(folder / "config.json", CRED_A)
        _write_dotenv(folder, CRED_B)

        success, _source, credentials = _lookup(profile="prod")

        assert success is True
        assert credentials == CRED_B
        assert "Notice [" not in capsys.readouterr().err

    def test_dotenv_and_config_that_differ_give_a_notice_that_names_the_source(self, workdir, capsys):
        dotenv_path = _write_dotenv(workdir, CRED_A)
        config_path = _write_config(workdir / "config.json", CRED_B)

        success, source, credentials = _lookup()

        assert success is True
        assert source == "Environment variables"
        assert credentials == CRED_A
        err = capsys.readouterr().err
        assert err.count("Notice [dotenv_and_config_differ]") == 1
        assert f"{dotenv_path} and {config_path.resolve()} hold different credentials." in err
        assert f"This run uses the .env file ({dotenv_path})." in err

    def test_the_notice_names_the_environment_when_it_wins(self, workdir, monkeypatch, capsys):
        _set_env(monkeypatch, CRED_A)
        _write_dotenv(workdir, CRED_A)
        _write_config(workdir / "config.json", CRED_B)

        _lookup()

        assert "This run uses the environment variables." in capsys.readouterr().err

    def test_the_notice_names_a_mix_of_environment_and_dotenv(self, workdir, monkeypatch, capsys):
        monkeypatch.setenv("ORG_ID", CRED_B["org_id"])
        _write_dotenv(workdir, CRED_A)
        _write_config(workdir / "config.json", CRED_B)

        _lookup()

        assert "This run uses the environment variables together with the .env file" in capsys.readouterr().err

    def test_the_notice_names_the_profile_when_it_wins(self, workdir, capsys):
        _write_config(_profile_folder("prod") / "config.json", CRED_A)
        _write_dotenv(workdir, CRED_A)
        _write_config(workdir / "config.json", CRED_B)

        _lookup(profile="prod")

        assert "This run uses the profile prod." in capsys.readouterr().err

    def test_the_notice_names_the_config_file_when_it_wins(self, workdir, monkeypatch, capsys):
        # python-dotenv does not override a variable that is set, even to an empty value.
        monkeypatch.setenv("SECRET", " ")
        _write_dotenv(workdir, CRED_A)
        config_path = _write_config(workdir / "config.json", CRED_B)

        success, _source, credentials = _lookup()

        assert success is True
        assert credentials == CRED_B
        assert f"This run uses the config file ({config_path.resolve()})." in capsys.readouterr().err

    def test_the_same_credential_in_both_files_gives_no_notice(self, workdir, capsys):
        _write_dotenv(workdir, CRED_A)
        _write_config(
            workdir / "config.json", {**CRED_A, "scopes": "openid, AdobeID, additional_info.projectedProductContext"}
        )

        _lookup()

        assert "Notice [" not in capsys.readouterr().err

    def test_a_dotenv_in_a_parent_folder_is_compared_too(self, workdir, capsys):
        dotenv_path = _write_dotenv(workdir.parent, CRED_A)
        _write_config(workdir / "config.json", CRED_B)

        success, _source, credentials = _lookup()

        assert success is True
        assert credentials == CRED_A
        err = capsys.readouterr().err
        assert err.count("Notice [dotenv_and_config_differ]") == 1
        assert f"This run uses the .env file ({dotenv_path})." in err
        assert "Release 3.15 will read a .env file in the working folder only." in err

    def test_a_dotenv_in_the_working_folder_has_no_parent_folder_sentence(self, workdir, capsys):
        _write_dotenv(workdir, CRED_A)
        _write_config(workdir / "config.json", CRED_B)

        _lookup()

        assert "in the working folder only" not in capsys.readouterr().err

    def test_a_partial_file_gives_no_differ_notice(self, workdir):
        _write_dotenv(workdir, _without(CRED_A, "secret"))
        _write_config(workdir / "config.json", CRED_B)
        api_client._bootstrap_dotenv(logging.getLogger("dotenv"))

        assert dotenv_and_config_differ("config.json") == (False, None)

    def test_a_config_file_that_is_not_json_gives_no_differ_notice(self, workdir):
        _write_dotenv(workdir, CRED_A)
        _write_private(workdir / "config.json", "not json")
        api_client._bootstrap_dotenv(logging.getLogger("dotenv"))

        assert dotenv_and_config_differ("config.json") == (False, None)

    def test_a_failed_lookup_gives_no_differ_notice(self, workdir, capsys):
        resolver = CredentialResolver(logging.getLogger("resolver"))
        with patch.object(resolver, "_resolve", return_value=({}, "other")):
            assert resolver.resolve() == ({}, "other")
        assert capsys.readouterr().err == ""


# ==================== THE SIGN-IN REQUEST ====================


def _answer(status: int, body: object):
    return lambda _fields: (status, body)


class TestSignIn:
    def test_a_token_is_ok(self, monkeypatch):
        seen = {}

        def _post(fields):
            seen.update(fields)
            return 200, {"access_token": "stub-token", "expires_in": 86399}

        monkeypatch.setattr(sign_in, "post_token_request", _post)

        result = sign_in.request_token({**CRED_A, "scopes": "openid,AdobeID"})

        assert result == sign_in.SignInResult(True)
        assert result.as_dict() == {"ok": True, "code": None, "message": None}
        assert seen == {
            "grant_type": "client_credentials",
            "client_id": CRED_A["client_id"],
            "client_secret": CRED_A["secret"],
            "scope": "openid,AdobeID",
        }

    @pytest.mark.parametrize(
        ("status", "body", "code"),
        [
            (200, {"page": "login"}, "unreachable"),
            (200, None, "unreachable"),
            (200, {"access_token": ""}, "unreachable"),
            (400, {"error": "invalid_client", "error_description": "invalid client_id parameter"}, "bad_client_id"),
            (401, {"error": "invalid_client", "error_description": "invalid client_secret parameter"}, "bad_secret"),
            (400, {"error": "invalid_scope", "error_description": "scope is not allowed"}, "scopes_rejected"),
            (400, {"error": "unauthorized_client", "error_description": "not allowed"}, "sign_in_failed"),
            (503, None, "sign_in_failed"),
            (500, ["not", "an", "object"], "sign_in_failed"),
        ],
    )
    def test_codes(self, monkeypatch, status, body, code):
        monkeypatch.setattr(sign_in, "post_token_request", _answer(status, body))

        result = sign_in.request_token(CRED_A)

        assert result.ok is False
        assert result.code == code
        assert result.message
        assert CRED_A["secret"] not in result.message

    @pytest.mark.parametrize(
        "error",
        [requests.ConnectionError("down"), requests.Timeout("slow"), OSError("down"), TimeoutError()],
    )
    def test_a_network_error_is_unreachable(self, monkeypatch, error):
        def _post(_fields):
            raise error

        monkeypatch.setattr(sign_in, "post_token_request", _post)

        assert sign_in.request_token(CRED_A).code == "unreachable"

    def test_adobes_message_is_kept_and_cut_to_200_characters(self, monkeypatch):
        monkeypatch.setattr(
            sign_in, "post_token_request", _answer(400, {"error": "other", "error_description": "x" * 500})
        )

        message = sign_in.request_token(CRED_A).message

        # Only Adobe's own text is cut. The words of the tool around it do not count.
        assert message == "Adobe's sign-in service answered HTTP 400. Adobe's message: " + "x" * 200

    def test_a_secret_in_adobes_message_is_removed(self, monkeypatch):
        description = f"client_secret {CRED_A['secret']} is not valid for this client"
        monkeypatch.setattr(
            sign_in, "post_token_request", _answer(400, {"error": "other", "error_description": description})
        )

        result = sign_in.request_token(CRED_A)

        assert result.message.endswith("Adobe's message: client_secret **** is not valid for this client")

    def test_the_secret_is_removed_before_the_text_is_cut(self, monkeypatch):
        # The secret crosses the limit of 200 characters, so a cut first would leave part of it.
        description = "x" * 190 + CRED_A["secret"]
        monkeypatch.setattr(
            sign_in, "post_token_request", _answer(400, {"error": "other", "error_description": description})
        )

        message = sign_in.request_token(CRED_A).message

        assert message.endswith("Adobe's message: " + "x" * 190 + "****")
        assert_no_secret_in(message, [CRED_A["secret"]])

    def test_a_full_client_id_in_adobes_message_is_masked(self, monkeypatch):
        description = f"The client {CRED_A['client_id']} may not use this grant"
        monkeypatch.setattr(
            sign_in, "post_token_request", _answer(400, {"error": "other", "error_description": description})
        )

        result = sign_in.request_token(CRED_A)

        assert CRED_A["client_id"] not in result.message
        assert result.message.endswith(f"The client {mask_client_id(CRED_A['client_id'])} may not use this grant")

    def test_an_answer_with_no_text_names_the_error_or_the_status(self, monkeypatch):
        monkeypatch.setattr(sign_in, "post_token_request", _answer(400, {"error": "access_denied"}))
        assert (
            sign_in.request_token(CRED_A).message
            == "Adobe's sign-in service answered HTTP 400. Adobe's message: access_denied"
        )

        monkeypatch.setattr(sign_in, "post_token_request", _answer(400, None))
        assert sign_in.request_token(CRED_A).message == "Adobe's sign-in service answered HTTP 400."

    @pytest.mark.parametrize("status", [429, 500, 502, 503, 504])
    @pytest.mark.parametrize(
        "body",
        [
            None,
            {"message": "Too many requests"},
            {"error": "server_error"},
            {"error": "temporarily_unavailable", "error_description": "Try again later"},
            # A 429 or a 5xx says nothing about the credential, whatever the body holds.
            {"error": "invalid_client", "error_description": "invalid client_secret parameter"},
            {"error": "invalid_scope", "error_description": "scope is not allowed"},
        ],
    )
    def test_429_and_5xx_are_sign_in_failed_and_name_the_status(self, monkeypatch, status, body):
        monkeypatch.setattr(sign_in, "post_token_request", _answer(status, body))

        result = sign_in.request_token(CRED_A)

        assert result.code == "sign_in_failed"
        assert result.message.startswith(f"Adobe's sign-in service answered HTTP {status}. ")
        assert "The cause can be at Adobe" in result.message
        assert "Wait a few minutes and try again." in result.message

    def test_a_429_keeps_adobes_text_after_the_status(self, monkeypatch):
        monkeypatch.setattr(
            sign_in,
            "post_token_request",
            _answer(429, {"error": "too_many_requests", "error_description": "y" * 300}),
        )

        message = sign_in.request_token(CRED_A).message

        assert message.endswith("Adobe's message: " + "y" * 200)

    def test_another_4xx_does_not_say_that_the_cause_can_be_at_adobe(self, monkeypatch):
        monkeypatch.setattr(sign_in, "post_token_request", _answer(400, {"error": "unauthorized_client"}))

        assert "The cause can be at Adobe" not in sign_in.request_token(CRED_A).message


class TestPostTokenRequest:
    """The one function that uses the network, run against a stubbed ``requests.post``."""

    @pytest.fixture(autouse=True)
    def _real_function(self, monkeypatch):
        # conftest blocks post_token_request for every test. Put the real one back here.
        monkeypatch.setattr(sign_in, "post_token_request", self.real)

    real = staticmethod(sign_in.post_token_request)

    def test_it_posts_a_form_to_adobes_sign_in_service(self):
        response = MagicMock(status_code=200)
        response.json.return_value = {"access_token": "stub-token"}
        with patch.object(sign_in.requests, "post", return_value=response) as post:
            status, body = sign_in.post_token_request({"grant_type": "client_credentials", "scope": "a,b"})

        assert (status, body) == (200, {"access_token": "stub-token"})
        args, kwargs = post.call_args
        assert args == ("https://ims-na1.adobelogin.com/ims/token/v3",)
        # requests encodes a dict as a form, as it does for the token request of cjapy.
        assert kwargs["data"] == {"grant_type": "client_credentials", "scope": "a,b"}
        assert kwargs["timeout"] == (10.0, 60.0)

    def test_an_answer_that_is_not_json_has_no_body(self):
        response = MagicMock(status_code=503)
        response.json.side_effect = requests.exceptions.JSONDecodeError("no json", "<html>busy</html>", 0)
        with patch.object(sign_in.requests, "post", return_value=response):
            assert sign_in.post_token_request({}) == (503, None)

    def test_the_request_uses_the_proxy_of_the_environment(self, monkeypatch):
        # cjapy signs in through requests, which reads HTTPS_PROXY. The live test must take
        # the same road, or it reports "unreachable" on a network where cjapy can sign in.
        seen = {}

        def _send(_session, request, **kwargs):
            seen["url"], seen["proxies"] = request.url, dict(kwargs["proxies"])
            raise requests.ConnectionError("stopped before any connection")

        monkeypatch.setenv("HTTPS_PROXY", "http://proxy.invalid:3128")
        monkeypatch.delenv("NO_PROXY", raising=False)
        monkeypatch.delenv("no_proxy", raising=False)
        monkeypatch.setattr(requests.Session, "send", _send)

        assert sign_in.request_token(CRED_A).code == "unreachable"
        assert seen["url"] == sign_in.IMS_SIGN_IN_URL
        assert seen["proxies"]["https"] == "http://proxy.invalid:3128"


# ==================== THE CONFIG CHECK ====================


class TestConfigCheck:
    def test_nothing_set(self, workdir):
        report = build_config_check()

        assert_matches_schema(report, "config-check-v1")
        assert report["ok"] is False
        assert report["source"] is None
        assert report["sources"] == []
        assert report["credential"] == {
            "org_id": None,
            "client_id": None,
            "secret_set": False,
            "scopes": None,
            "sandbox": None,
        }
        assert _codes(report["problems"]) == ["no_credential"]
        assert "No source gave a credential." in report["problems"][0]["message"]

    def test_a_profile_names_both_of_its_files(self, workdir):
        folder = _profile_folder("prod")
        _write_config(folder / "config.json", {**CRED_A, "sandbox": "dev"})
        _write_private(folder / ".env", f"ORG_ID={CRED_B['org_id']}\n")

        report = build_config_check(profile_flag="prod")

        assert_matches_schema(report, "config-check-v1")
        assert report["ok"] is True
        assert report["profile"] == "prod"
        assert report["source"] == {
            "kind": "flag_profile",
            "name": "profile prod config.json",
            "path": str(folder / "config.json"),
        }
        assert [(entry["name"], entry["path"], entry["used"]) for entry in report["sources"]] == [
            ("profile prod config.json", str(folder / "config.json"), True),
            ("profile prod .env", str(folder / ".env"), True),
        ]
        assert report["sources"][0]["fields"] == ["org_id", "client_id", "secret", "scopes", "sandbox"]
        assert report["sources"][1]["fields"] == ["org_id"]
        assert report["credential"]["org_id"] == CRED_B["org_id"]
        assert report["credential"]["sandbox"] == "dev"
        assert _codes(report["notices"]) == ["mixed_sources"]

    def test_a_profile_whose_dotenv_overrides_every_field(self, workdir):
        folder = _profile_folder("prod")
        _write_config(folder / "config.json", CRED_A)
        _write_dotenv(folder, CRED_B)

        report = build_config_check(profile_flag="prod")

        assert report["ok"] is True
        assert report["source"]["name"] == "profile prod .env"
        assert [(entry["used"], entry["skipped"]) for entry in report["sources"]] == [
            (False, "lower_priority"),
            (True, None),
        ]
        assert report["notices"] == []

    def test_a_profile_with_only_a_dotenv_file(self, workdir):
        _write_dotenv(_profile_folder("prod"), CRED_A)

        report = build_config_check(profile_flag="prod")

        assert report["ok"] is True
        assert [entry["name"] for entry in report["sources"]] == ["profile prod .env"]

    def test_the_profile_variable_is_named(self, workdir, monkeypatch):
        _write_config(_profile_folder("prod") / "config.json", CRED_A)
        monkeypatch.setenv("CJA_PROFILE", "prod")

        report = build_config_check()

        assert report["source"]["kind"] == "profile_variable"
        assert report["sources"][0]["variable"] == "CJA_PROFILE"
        assert "variable_set_by" not in report["sources"][0]

    def test_a_profile_variable_set_by_dotenv_names_the_file(self, workdir):
        _write_config(_profile_folder("other") / "config.json", CRED_B)
        dotenv_path = _write_dotenv(workdir, CRED_A, extra="CJA_PROFILE=other\n")

        report = build_config_check()

        assert report["profile"] == "other"
        assert report["sources"][0]["variable_set_by"] == str(dotenv_path)
        assert f"CJA_PROFILE was set by: {dotenv_path}" in render_config_check(report)
        kinds = [(entry["kind"], entry["skipped"]) for entry in report["sources"]]
        assert kinds == [("profile_variable", None), ("dotenv", "lower_priority")]

    def test_an_invalid_profile_name(self, workdir):
        report = build_config_check(profile_flag="../other")

        assert report["ok"] is False
        assert _codes(report["problems"]) == ["invalid_profile_name"]

    def test_a_missing_profile_does_not_fall_back(self, workdir, monkeypatch):
        _set_env(monkeypatch, CRED_B)
        _write_config(workdir / "config.json", CRED_B)

        report = build_config_check(profile_flag="missing")

        assert report["ok"] is False
        assert report["source"] is None
        assert _codes(report["problems"]) == ["profile_not_found"]
        assert [(entry["kind"], entry["skipped"]) for entry in report["sources"]] == [
            ("environment", "lower_priority"),
            ("default_config", "lower_priority"),
        ]

    def test_an_empty_profile_folder(self, workdir):
        _profile_folder("prod").mkdir(parents=True)

        report = build_config_check(profile_flag="prod")

        assert _codes(report["problems"]) == ["no_credential"]
        assert "has no credential" in report["problems"][0]["message"]

    def test_a_partial_profile(self, workdir, monkeypatch):
        _write_config(_profile_folder("prod") / "config.json", _without(CRED_A, "secret"))
        _set_env(monkeypatch, CRED_B)

        report = build_config_check(profile_flag="prod")

        assert_matches_schema(report, "config-check-v1")
        assert report["ok"] is False
        assert report["problems"][0]["code"] == "partial_source"
        assert report["problems"][0]["missing"] == ["secret"]
        assert report["sources"][0]["skipped"] == "partial"
        assert report["credential"]["client_id"] == "aaaa****4444"
        assert report["credential"]["secret_set"] is False

    def test_environment_and_dotenv_are_named_apart(self, workdir, monkeypatch):
        _set_env(monkeypatch, _without(CRED_A, "secret", "scopes"))
        dotenv_path = _write_dotenv(workdir, CRED_B)
        _write_config(workdir / "config.json", CRED_B)

        report = build_config_check()

        assert_matches_schema(report, "config-check-v1")
        assert report["ok"] is True
        assert report["source"]["kind"] == "environment"
        summary = [(entry["kind"], entry["path"], entry["used"], entry["fields"]) for entry in report["sources"][:2]]
        assert summary == [
            ("environment", None, True, ["org_id", "client_id"]),
            ("dotenv", str(dotenv_path), True, ["org_id", "client_id", "secret", "scopes"]),
        ]
        assert report["sources"][2]["skipped"] == "lower_priority"
        assert set(_codes(report["notices"])) == {"mixed_sources"}

    def test_a_dotenv_in_a_parent_folder_is_named_with_its_path(self, workdir):
        dotenv_path = _write_dotenv(workdir.parent, CRED_A)

        report = build_config_check()

        assert report["ok"] is True
        assert report["source"] == {"kind": "dotenv", "name": ".env file", "path": str(dotenv_path)}

    def test_a_dotenv_that_the_environment_fully_overrides(self, workdir, monkeypatch):
        _set_env(monkeypatch, CRED_A)
        _write_dotenv(workdir, CRED_B)

        report = build_config_check()

        assert report["source"]["kind"] == "environment"
        assert [(entry["kind"], entry["used"], entry["skipped"]) for entry in report["sources"]] == [
            ("environment", True, None),
            ("dotenv", False, "lower_priority"),
        ]

    def test_a_dotenv_that_is_turned_off_is_not_listed(self, workdir, monkeypatch):
        # PYTHON_DOTENV_DISABLED stops the run from reading the file, so it is not a source.
        _write_dotenv(workdir, CRED_A)
        monkeypatch.setenv("PYTHON_DOTENV_DISABLED", "1")

        report = build_config_check()

        assert report["ok"] is False
        assert report["sources"] == []
        assert report["warnings"] == []

    def test_a_dotenv_whose_values_did_not_reach_the_environment_is_listed_as_not_used(self, workdir, monkeypatch):
        _write_dotenv(workdir, CRED_A)
        record_dotenv_load(str(workdir / ".env"), set())
        monkeypatch.setattr(show_config_module, "bootstrap_dotenv", lambda _logger: None)

        report = build_config_check()

        assert report["ok"] is False
        assert [(entry["kind"], entry["skipped"]) for entry in report["sources"]] == [("dotenv", "lower_priority")]

    def test_a_partial_environment_falls_back_to_the_config_file(self, workdir, monkeypatch):
        _set_env(monkeypatch, _without(CRED_A, "secret"))
        _write_config(workdir / "config.json", CRED_B)

        report = build_config_check()

        assert report["ok"] is True
        assert report["source"]["kind"] == "default_config"
        assert report["sources"][0] == {
            "kind": "environment",
            "name": "environment variables",
            "path": None,
            "used": False,
            "fields": ["org_id", "client_id", "scopes"],
            "skipped": "partial",
            "missing": ["secret"],
        }
        assert report["notices"][0]["code"] == "partial_source_skipped"
        assert report["notices"][0]["missing"] == ["secret"]
        assert "reads the config file" in report["notices"][0]["message"]

    def test_a_partial_environment_with_nothing_below_it(self, workdir, monkeypatch):
        _set_env(monkeypatch, _without(CRED_A, "secret"))

        report = build_config_check()

        assert report["ok"] is False
        assert _codes(report["problems"]) == ["no_credential"]
        assert "finds no other credential" in report["notices"][0]["message"]

    def test_a_partial_environment_does_not_blame_a_dotenv_that_set_nothing(self, workdir, monkeypatch):
        _set_env(monkeypatch, {"org_id": CRED_A["org_id"]})
        monkeypatch.setenv("CLIENT_ID", " ")
        monkeypatch.setenv("SECRET", " ")
        monkeypatch.setenv("SCOPES", " ")
        _write_dotenv(workdir, _without(CRED_B, "org_id"))

        report = build_config_check()

        assert [(entry["kind"], entry["skipped"]) for entry in report["sources"]] == [
            ("environment", "partial"),
            ("dotenv", "lower_priority"),
        ]

    def test_an_environment_without_scopes_stops_the_run(self, workdir, monkeypatch):
        _set_env(monkeypatch, _without(CRED_A, "scopes"))
        _write_dotenv(workdir.parent, {"org_id": CRED_A["org_id"]})
        _write_config(workdir / "config.json", CRED_B)

        report = build_config_check()

        assert report["ok"] is False
        assert report["problems"][0]["code"] == "partial_source"
        assert report["problems"][0]["missing"] == ["scopes"]
        assert [(entry["kind"], entry["skipped"]) for entry in report["sources"]] == [
            ("environment", "partial"),
            ("dotenv", "lower_priority"),
            ("default_config", "lower_priority"),
        ]

    def test_an_environment_with_a_bad_value_is_skipped_with_a_reason(self, workdir, monkeypatch):
        _set_env(monkeypatch, {**CRED_A, "client_id": "short"})
        _write_config(workdir / "config.json", CRED_B)

        report = build_config_check()

        assert report["source"]["kind"] == "default_config"
        assert report["sources"][0]["skipped"] is None
        assert "not valid" in report["sources"][0]["reason"]
        assert "not valid" in render_config_check(report)
        assert report["notices"] == []

    def test_only_the_sandbox_variable_is_not_a_partial_source(self, workdir, monkeypatch):
        monkeypatch.setenv("SANDBOX", "dev")
        _write_config(workdir / "config.json", CRED_B)

        report = build_config_check()

        assert report["ok"] is True
        assert report["sources"][0] == {
            "kind": "environment",
            "name": "environment variables",
            "path": None,
            "used": False,
            "fields": ["sandbox"],
            "skipped": None,
        }
        assert report["notices"] == []

    def test_an_explicit_config_file(self, workdir):
        path = _write_config(workdir / "other.json", CRED_A)

        report = build_config_check(config_file=str(path), config_file_given=True)

        assert report["source"] == {
            "kind": "flag_config",
            "name": "config file other.json",
            "path": str(path.resolve()),
        }

    def test_an_explicit_config_file_that_is_missing(self, workdir):
        report = build_config_check(config_file="missing.json", config_file_given=True)

        assert report["ok"] is False
        assert _codes(report["problems"]) == ["file_unreadable"]
        assert report["problems"][0]["message"] == (
            "The file missing.json does not exist. Fix the file, or give the credential in another way."
        )
        assert report["problems"][0]["path"] == "missing.json"

    def test_a_missing_default_config_file_is_no_credential(self, workdir):
        report = build_config_check()

        assert _codes(report["problems"]) == ["no_credential"]

    @pytest.mark.parametrize(
        ("text", "problem"),
        [
            ("not json", "is not valid JSON"),
            ('{"org_id": ', "is not valid JSON"),
            ("[1, 2]", "does not hold one JSON object"),
        ],
    )
    @pytest.mark.parametrize("given", [False, True])
    def test_a_config_file_that_cannot_be_used(self, workdir, text, problem, given):
        path = _write_private(workdir / "config.json", text)

        report = build_config_check(config_file="config.json", config_file_given=given)

        assert report["ok"] is False
        assert report["sources"] == []
        assert _codes(report["problems"]) == ["file_unreadable"]
        assert report["problems"][0]["message"] == (
            f"The file {path.resolve()} {problem}. Fix the file, or give the credential in another way."
        )

    def test_a_config_file_that_cannot_be_used_stops_the_lookup_with_its_name(self, workdir):
        path = _write_private(workdir / "config.json", "[]")

        success, source, credentials = _lookup()

        assert success is False
        assert credentials is None
        assert f"{path.resolve()} does not hold one JSON object" in source

    def test_a_config_file_that_cannot_be_used_is_not_read_when_a_higher_source_wins(self, workdir, monkeypatch):
        _set_env(monkeypatch, CRED_A)
        _write_private(workdir / "config.json", "not json")

        report = build_config_check()
        success, _source, credentials = _lookup()

        assert report["ok"] is True
        assert report["problems"] == []
        assert success is True
        assert credentials == CRED_A

    def test_a_profile_file_that_cannot_be_used_stops_the_lookup(self, workdir, monkeypatch):
        path = _write_private(_profile_folder("prod") / "config.json", '{"org_id": ')
        _set_env(monkeypatch, CRED_B)

        report = build_config_check(profile_flag="prod")
        success, _source, credentials = _lookup(profile="prod")

        assert report["ok"] is False
        assert _codes(report["problems"]) == ["file_unreadable"]
        assert str(path) in report["problems"][0]["message"]
        assert "is not valid JSON" in report["problems"][0]["message"]
        assert report["source"] is None
        assert success is False
        assert credentials is None

    def test_a_profile_file_that_cannot_be_used_beside_a_dotenv_gives_a_warning(self, workdir, capsys):
        folder = _profile_folder("prod")
        path = _write_private(folder / "config.json", "[]")
        _write_dotenv(folder, CRED_A)

        report = build_config_check(profile_flag="prod")
        success, _source, credentials = _lookup(profile="prod")

        # This release keeps using the .env file of the profile, as before.
        assert report["ok"] is True
        assert report["problems"] == []
        assert report["source"]["path"] == str(folder / ".env")
        assert success is True
        assert credentials == CRED_A
        assert _codes(report["warnings"]) == ["profile_config_not_read"]
        assert report["warnings"][0]["path"] == str(path)
        assert report["warnings"][0]["message"] == (
            f"{path} does not hold one JSON object, so this run does not read it. "
            f"It uses the .env file in the same profile folder ({folder / '.env'}). Fix config.json or remove it. "
            "Release 3.15 will stop with an error instead."
        )
        err = capsys.readouterr().err
        assert err.count("Warning [profile_config_not_read]") == 1

    def test_a_partial_config_file(self, workdir):
        _write_config(workdir / "config.json", _without(CRED_A, "scopes"))

        report = build_config_check()

        assert report["ok"] is False
        assert report["problems"][0]["missing"] == ["scopes"]
        assert report["sources"][0]["skipped"] == "partial"

    @pytest.mark.parametrize("text", ["{}", '{"ORG_ID": "x"}'])
    def test_a_config_file_with_no_credential(self, workdir, text):
        _write_private(workdir / "config.json", text)

        report = build_config_check()

        assert report["ok"] is False
        assert report["sources"] == []
        assert _codes(report["problems"]) == ["no_credential"]
        assert "holds no credential field" in report["problems"][0]["message"]

    def test_profile_flag_and_config_flag_give_a_notice(self, workdir):
        _write_config(_profile_folder("prod") / "config.json", CRED_A)
        path = _write_config(workdir / "other.json", CRED_B)

        report = build_config_check(profile_flag="prod", config_file=str(path), config_file_given=True)

        assert report["ok"] is True
        assert report["source"]["kind"] == "flag_profile"
        assert _codes(report["notices"]) == ["profile_and_config_both_given"]
        assert "Release 3.15 will stop with an error instead." in report["notices"][0]["message"]

    def test_profile_variable_and_config_flag_give_a_notice(self, workdir, monkeypatch):
        _write_config(_profile_folder("prod") / "config.json", CRED_A)
        monkeypatch.setenv("CJA_PROFILE", "prod")
        path = _write_config(workdir / "other.json", CRED_B)

        report = build_config_check(config_file=str(path), config_file_given=True)

        assert report["source"]["kind"] == "profile_variable"
        assert "Release 3.15 will use the config file instead." in report["notices"][0]["message"]

    def test_dotenv_and_config_that_differ_give_a_notice(self, workdir):
        _write_dotenv(workdir, CRED_A)
        _write_config(workdir / "config.json", CRED_B)

        report = build_config_check()

        assert _codes(report["notices"]) == ["dotenv_and_config_differ"]
        assert "This run uses the .env file" in report["notices"][0]["message"]

    @posix_only
    def test_files_that_others_can_read_are_listed_as_warnings(self, workdir, capsys):
        _write_dotenv(workdir, CRED_A).chmod(0o644)
        _write_config(workdir / "config.json", CRED_A).chmod(0o640)

        report = build_config_check()

        assert _codes(report["warnings"]) == ["file_readable_by_others", "file_readable_by_others"]
        assert [Path(item["path"]).name for item in report["warnings"]] == [".env", "config.json"]
        assert capsys.readouterr().err.count("Warning [file_readable_by_others]") == 2

    def test_the_check_makes_no_log_line_at_warning_level(self, workdir, monkeypatch, caplog):
        _set_env(monkeypatch, _without(CRED_A, "secret"))

        with caplog.at_level(logging.WARNING):
            build_config_check()

        assert caplog.records == []

    @pytest.mark.parametrize(
        ("build", "kind"),
        [
            (lambda work, mp: _write_config(_profile_folder("prod") / "config.json", CRED_A), "flag_profile"),
            (lambda work, mp: _set_env(mp, CRED_A), "environment"),
            (lambda work, mp: _write_dotenv(work, CRED_A), "dotenv"),
            (lambda work, mp: _write_config(work / "config.json", CRED_A), "default_config"),
        ],
    )
    def test_the_check_agrees_with_the_real_lookup(self, workdir, monkeypatch, build, kind):
        build(workdir, monkeypatch)
        profile = "prod" if kind == "flag_profile" else None

        report = build_config_check(profile_flag=profile)
        success, _source, credentials = _lookup(profile=profile)

        assert report["ok"] is True
        assert success is True
        assert report["source"]["kind"] == kind
        assert credentials == CRED_A


class TestRenderConfigCheck:
    def test_a_ready_credential(self, workdir):
        path = _write_config(workdir / "config.json", {**CRED_A, "sandbox": "dev"})

        text = render_config_check(build_config_check())

        assert "Result: ready" in text
        assert "Profile: (none)" in text
        assert "  - config file config.json (used)" in text
        assert f"      file: {path.resolve()}" in text
        assert "      fields: org_id, client_id, secret, scopes, sandbox" in text
        assert "  client_id: aaaa****4444" in text
        assert "  secret: ****" in text
        assert "  sandbox: dev" in text
        assert "cja_auto_sdr --validate-config" in text
        assert "Problems:" not in text
        assert CRED_A["secret"] not in text

    def test_no_credential(self, workdir):
        text = render_config_check(build_config_check())

        assert "Result: not ready" in text
        assert "  (no source holds a value)" in text
        assert "  secret: not set" in text
        assert "  sandbox: not set (optional)" in text
        assert "  - [no_credential] No source gave a credential." in text
        assert "--validate-config" not in text

    def test_skipped_sources_and_notices(self, workdir, monkeypatch):
        _set_env(monkeypatch, _without(CRED_A, "secret", "scopes"))
        _write_config(workdir / "config.json", CRED_B)

        text = render_config_check(build_config_check())

        assert "  - environment variables (skipped, missing secret, scopes)" in text
        assert "      variables: ORG_ID, CLIENT_ID" in text
        assert "Notices:" in text
        assert "  - [partial_source_skipped] The environment variables hold part of a credential." in text

    def test_a_lower_source(self, workdir, monkeypatch):
        _set_env(monkeypatch, CRED_A)
        _write_config(workdir / "config.json", CRED_B)

        text = render_config_check(build_config_check())

        assert "  - config file config.json (not used, a higher source won)" in text
        assert "Profile: (none)" in text


# ==================== THE COMMAND LINE ====================


@pytest.mark.usefixtures("clean_root_logging")
class TestShowConfigCommand:
    def test_text_output(self, workdir, capsys):
        _write_config(workdir / "config.json", CRED_A)

        code, out, err = run_cli(["--show-config"], capsys)

        assert code == 0
        assert "CREDENTIAL CONFIGURATION" in out
        assert "Result: ready" in out
        assert err == ""

    def test_json_output_with_format(self, workdir, capsys):
        _write_config(workdir / "config.json", CRED_A)

        code, out, _err = run_cli(["--show-config", "--format", "json"], capsys)

        assert code == 0
        assert_matches_schema(json.loads(out), "config-check-v1")

    def test_json_output_with_config_json(self, workdir, capsys):
        code, out, _err = run_cli(["--show-config", "--config-json"], capsys)

        report = json.loads(out)
        assert code == 1
        assert report["schema"] == "adobe-credentials/v1/config-check"
        assert report["ok"] is False

    def test_json_output_with_agent_mode(self, workdir, capsys):
        _write_config(workdir / "config.json", CRED_A)

        code, out, _err = run_cli(["--show-config", "--agent-mode"], capsys)

        assert code == 0
        assert json.loads(out)["ok"] is True

    def test_config_is_a_second_name_for_config_file(self, workdir, capsys):
        path = _write_config(workdir / "other.json", CRED_A)

        for flag in ("--config", "--config-file"):
            code, out, _err = run_cli([flag, str(path), "--show-config", "--format", "json"], capsys)
            assert code == 0
            assert json.loads(out)["source"]["kind"] == "flag_config"

        code, out, _err = run_cli([f"--config={path}", "--show-config", "--format", "json"], capsys)
        assert json.loads(out)["source"]["path"] == str(path.resolve())

    def test_the_short_profile_flag_counts_as_the_flag(self, workdir, capsys, monkeypatch):
        _write_config(_profile_folder("prod") / "config.json", CRED_A)
        monkeypatch.setenv("CJA_PROFILE", "prod")

        _code, out, _err = run_cli(["--show-config", "--format", "json"], capsys)
        assert json.loads(out)["source"]["kind"] == "profile_variable"

        _code, out, _err = run_cli(["-p", "prod", "--show-config", "--format", "json"], capsys)
        assert json.loads(out)["source"]["kind"] == "flag_profile"

        _code, out, _err = run_cli(["--profile=prod", "--show-config", "--format", "json"], capsys)
        assert json.loads(out)["source"]["kind"] == "flag_profile"

    def test_profile_and_config_file_are_reported_in_the_check_only(self, workdir, capsys):
        _write_config(_profile_folder("prod") / "config.json", CRED_A)
        path = _write_config(workdir / "other.json", CRED_B)

        code, out, err = run_cli(
            ["--profile", "prod", "--config-file", str(path), "--show-config", "--format", "json"], capsys
        )

        assert code == 0
        assert [notice["code"] for notice in json.loads(out)["notices"]] == ["profile_and_config_both_given"]
        assert "Notice [" not in err

    def test_output_is_ignored_with_a_warning(self, workdir, capsys):
        _write_config(workdir / "config.json", CRED_A)

        code, out, err = run_cli(["--show-config", "--format", "json", "--output", "report.json"], capsys)

        assert code == 0
        assert json.loads(out)["ok"] is True
        assert "--output is ignored with --show-config" in err
        assert not (workdir / "report.json").exists()

    def test_show_config_cannot_run_with_watch(self, workdir, capsys):
        code, _out, err = run_cli(["--watch", "dv_1", "--interval", "1h", "--show-config"], capsys)

        assert code == 1
        assert "--watch is incompatible with --show-config" in err

    def test_config_status_keeps_its_json_keys(self, workdir, capsys):
        _write_config(workdir / "config.json", CRED_A)

        code, out, _err = run_cli(["--config-status", "--config-json"], capsys)

        status = json.loads(out)
        assert code == 0
        assert set(status) == {"source", "source_type", "profile", "config_file", "credentials", "valid"}
        assert status["credentials"]["client_id"] == {"value": "aaaa****4444", "set": True, "required": True}


@pytest.mark.usefixtures("clean_root_logging")
class TestProfileAndConfigNotice:
    def test_both_flags_warn_and_the_profile_is_used(self, workdir, capsys):
        _write_config(_profile_folder("prod") / "config.json", CRED_A)
        path = _write_config(workdir / "other.json", CRED_B)

        code, out, err = run_cli(
            ["--profile", "prod", "--config-file", str(path), "--config-status", "--config-json"], capsys
        )

        status = json.loads(out)
        assert code == 0
        assert status["source"] == "Profile: prod"
        assert err.count("Notice [profile_and_config_both_given]") == 1
        assert "--profile and --config-file were both given." in err
        assert "This run uses the profile prod" in err

    def test_the_profile_variable_and_the_config_flag_warn(self, workdir, capsys, monkeypatch):
        _write_config(_profile_folder("prod") / "config.json", CRED_A)
        monkeypatch.setenv("CJA_PROFILE", "prod")
        path = _write_config(workdir / "other.json", CRED_B)

        code, _out, err = run_cli(["--config", str(path), "--config-status", "--config-json"], capsys)

        assert code == 0
        assert "CJA_PROFILE is set and --config-file was given." in err

    def test_a_config_file_alone_gives_no_notice(self, workdir, capsys):
        path = _write_config(workdir / "other.json", CRED_B)

        code, _out, err = run_cli(["--config-file", str(path), "--config-status", "--config-json"], capsys)

        assert code == 0
        assert "Notice [" not in err

    def test_a_profile_alone_gives_no_notice(self, workdir, capsys):
        _write_config(_profile_folder("prod") / "config.json", CRED_A)

        code, _out, err = run_cli(["--profile", "prod", "--config-status", "--config-json"], capsys)

        assert code == 0
        assert "Notice [" not in err


# ==================== THE LIVE TEST ====================


def _run_profile_test(capsys, *, product=None, output_format="table", name="prod"):
    """Run the live test. *product* is the answer of getDataViews, an error, or a cjapy client."""
    if isinstance(product, cjapy.CJA):
        cja = product
    else:
        cja = MagicMock()
        if isinstance(product, Exception):
            cja.getDataViews.side_effect = product
        else:
            cja.getDataViews.return_value = product
    with (
        patch("cja_auto_sdr.generator.cjapy") as cjapy_module,
        patch("cja_auto_sdr.generator._config_from_env"),
    ):
        cjapy_module.CJA.return_value = cja
        passed = profiles.test_profile(name, output_format=output_format)
    captured = capsys.readouterr()
    return passed, captured.out, captured.err, cja


class TestProfileTest:
    @pytest.fixture(autouse=True)
    def _profile(self, workdir):
        _write_config(_profile_folder("prod") / "config.json", CRED_A)

    @pytest.mark.usefixtures("sign_in_ok")
    def test_both_steps_pass(self, capsys):
        passed, out, err, _cja = _run_profile_test(capsys, product=[{"id": "dv_1"}, {"id": "dv_2"}])

        assert passed is True
        assert "3. Signing in to Adobe..." in out
        assert "   Sign-in: OK" in out
        assert "4. Asking Customer Journey Analytics for the data views (getDataViews)..." in out
        assert "   Data views: OK" in out
        assert "   Data views accessible: 2" in out
        assert "Profile test: PASSED" in out
        assert err == ""

    def test_sign_in_sends_the_values_that_cjapy_gets(self, capsys, monkeypatch):
        seen = {}

        def _post(fields):
            seen.update(fields)
            return 200, {"access_token": "stub-token"}

        monkeypatch.setattr(sign_in, "post_token_request", _post)
        _write_config(_profile_folder("spaced") / "config.json", {**CRED_A, "scopes": " openid, AdobeID "})

        passed, _out, _err, _cja = _run_profile_test(capsys, product=[], name="spaced")

        assert passed is True
        assert seen["scope"] == "openid,AdobeID"
        assert seen["client_id"] == CRED_A["client_id"]

    def test_empty_values_are_sent_as_empty_text(self, monkeypatch):
        seen = {}

        def _post(fields):
            seen.update(fields)
            return 400, {"error": "invalid_client", "error_description": "invalid client_id parameter"}

        monkeypatch.setattr(sign_in, "post_token_request", _post)

        assert sign_in.request_token({"client_id": None}).code == "bad_client_id"
        assert seen == {"grant_type": "client_credentials", "client_id": "", "client_secret": "", "scope": ""}

    @pytest.mark.usefixtures("sign_in_ok")
    def test_json_output_has_the_live_test_shape(self, capsys):
        passed, out, err, _cja = _run_profile_test(capsys, product=[{"id": "dv_1"}], output_format="json")

        result = json.loads(out)
        assert passed is True
        assert_matches_schema(result, "live-test-v1")
        assert result["ok"] is True
        assert result["source"] == {"kind": "flag_profile", "name": "profile prod"}
        assert result["sign_in"] == {"ok": True, "code": None, "message": None}
        assert result["product_access"] == {"ok": True, "code": None, "message": None, "data_views": 1}
        assert err == ""

    @pytest.mark.usefixtures("sign_in_ok")
    def test_no_data_views_still_passes(self, capsys):
        passed, out, _err, _cja = _run_profile_test(capsys, product=None, output_format="json")

        assert passed is True
        assert json.loads(out)["product_access"]["data_views"] == 0

    def test_a_rejected_secret_stops_before_the_product_call(self, capsys, monkeypatch):
        monkeypatch.setattr(
            sign_in,
            "post_token_request",
            _answer(401, {"error": "invalid_client", "error_description": "invalid client_secret parameter"}),
        )

        passed, out, err, cja = _run_profile_test(capsys, product=[{"id": "dv_1"}])

        assert passed is False
        cja.getDataViews.assert_not_called()
        assert "Sign-in: FAILED (bad_secret)" in err
        assert "Adobe knows the client ID and rejected the secret." in err
        assert "4. Data views (getDataViews): NOT RUN, because sign-in failed" in err
        assert "Profile test: FAILED" in err
        assert CRED_A["secret"] not in out + err

    def test_a_failed_sign_in_in_json(self, capsys, monkeypatch):
        monkeypatch.setattr(
            sign_in,
            "post_token_request",
            _answer(400, {"error": "invalid_client", "error_description": "invalid client_id parameter"}),
        )

        passed, out, _err, _cja = _run_profile_test(capsys, output_format="json")

        result = json.loads(out)
        assert passed is False
        assert_matches_schema(result, "live-test-v1")
        assert result["ok"] is False
        assert result["sign_in"]["ok"] is False
        assert result["sign_in"]["code"] == "bad_client_id"
        assert result["product_access"] == {"ok": None, "code": None, "message": None}

    @pytest.mark.usefixtures("sign_in_ok")
    def test_no_access_to_the_product(self, capsys):
        from cja_auto_sdr.core.exceptions import APIError

        error = APIError("Forbidden", status_code=403, operation="getDataViews")
        passed, out, err, _cja = _run_profile_test(capsys, product=error, output_format="json")

        result = json.loads(out)
        assert passed is False
        assert result["sign_in"]["ok"] is True
        assert result["product_access"]["ok"] is False
        assert result["product_access"]["code"] == "no_product_access"
        assert "CJA product profile" in result["product_access"]["message"]
        assert "Customer Journey Analytics API" in result["product_access"]["message"]
        assert "Data views: FAILED (no_product_access)" in err

    @pytest.mark.usefixtures("sign_in_ok")
    def test_an_answer_without_content_is_a_failed_check_and_not_no_access(self, capsys):
        # cjapy raises KeyError("content") for any answer without a listing in it. That
        # does not show whether the credential has access.
        passed, out, err, _cja = _run_profile_test(capsys, product=KeyError("content"), output_format="json")

        product_access = json.loads(out)["product_access"]
        assert passed is False
        assert product_access["code"] == "product_check_failed"
        assert "the tool could not read the answer" in product_access["message"]
        assert "Data views: FAILED (product_check_failed)" in err

    @pytest.mark.usefixtures("sign_in_ok")
    def test_a_product_that_cannot_be_reached(self, capsys):
        passed, out, err, _cja = _run_profile_test(capsys, product=ConnectionError("network down"))

        assert passed is False
        assert "Data views: FAILED (unreachable)" in err
        assert "The Customer Journey Analytics call failed: network down" in err
        assert "Common issues:" in out

    @pytest.mark.usefixtures("sign_in_ok")
    def test_a_long_product_error_is_cut(self, capsys):
        passed, out, _err, _cja = _run_profile_test(capsys, product=ConnectionError("y" * 500), output_format="json")

        message = json.loads(out)["product_access"]["message"]
        assert passed is False
        assert message == "The Customer Journey Analytics call failed: " + "y" * 200

    @pytest.mark.usefixtures("sign_in_ok")
    @pytest.mark.parametrize("status", [429, 500, 503, 400, 404])
    def test_an_http_error_other_than_401_and_403_is_a_failed_check(self, capsys, status):
        cja = stub_cjapy_client(status, b'{"error_code": "x", "message": "stub"}')

        passed, out, _err, _cja = _run_profile_test(capsys, product=cja, output_format="json")

        result = json.loads(out)
        assert passed is False
        assert_matches_schema(result, "live-test-v1")
        assert result["sign_in"]["ok"] is True
        assert result["product_access"]["ok"] is False
        assert result["product_access"]["code"] == "product_check_failed"
        assert f"answered the data views call with HTTP {status}." in result["product_access"]["message"]
        assert "CJA product profile" not in result["product_access"]["message"]

    @pytest.mark.usefixtures("sign_in_ok")
    @pytest.mark.parametrize("status", [401, 403])
    def test_http_401_and_403_from_cjapy_are_no_access(self, capsys, status):
        cja = stub_cjapy_client(status, b'{"error_code": "403003", "message": "Forbidden"}')

        passed, out, _err, _cja = _run_profile_test(capsys, product=cja, output_format="json")

        product_access = json.loads(out)["product_access"]
        assert passed is False
        assert product_access["code"] == "no_product_access"
        assert "CJA product profile" in product_access["message"]

    @pytest.mark.usefixtures("sign_in_ok")
    def test_an_answer_that_is_not_json_is_a_failed_check(self, capsys):
        cja = stub_cjapy_client(200, b"<html>not json</html>")

        passed, out, err, _cja = _run_profile_test(capsys, product=cja)

        assert passed is False
        assert "Data views: FAILED (product_check_failed)" in err
        assert "the tool could not read the answer" in err
        # The hints about access do not apply to an answer that says nothing about access.
        assert "Common issues:" not in out

    @pytest.mark.usefixtures("sign_in_ok")
    def test_an_empty_list_from_cjapy_is_access(self, capsys):
        cja = stub_cjapy_client(200, b'{"content": [], "last": true}')

        passed, out, _err, _cja = _run_profile_test(capsys, product=cja, output_format="json")

        product_access = json.loads(out)["product_access"]
        assert passed is True
        assert product_access == {"ok": True, "code": None, "message": None, "data_views": 0}

    @pytest.mark.usefixtures("sign_in_ok")
    def test_no_answer_from_cjapy_is_unreachable(self, capsys):
        passed, out, _err, _cja = _run_profile_test(capsys, product=stub_cjapy_client(None), output_format="json")

        product_access = json.loads(out)["product_access"]
        assert passed is False
        assert product_access["code"] == "unreachable"
        assert "stubbed connection error" in product_access["message"]

    @pytest.mark.usefixtures("sign_in_ok")
    def test_an_error_payload_with_a_status_is_a_failed_check(self, capsys):
        passed, out, _err, _cja = _run_profile_test(
            capsys, product={"statusCode": 502, "message": "bad gateway"}, output_format="json"
        )

        product_access = json.loads(out)["product_access"]
        assert passed is False
        assert product_access["code"] == "product_check_failed"
        assert "with HTTP 502." in product_access["message"]

    @pytest.mark.usefixtures("sign_in_ok")
    def test_a_payload_that_is_not_a_listing_is_a_failed_check(self, capsys):
        passed, out, _err, _cja = _run_profile_test(capsys, product="not a listing", output_format="json")

        product_access = json.loads(out)["product_access"]
        assert passed is False
        assert product_access["code"] == "product_check_failed"
        assert "the tool could not read the answer" in product_access["message"]

    @pytest.mark.usefixtures("sign_in_ok")
    def test_an_api_error_with_a_status_is_a_failed_check(self, capsys):
        from cja_auto_sdr.core.exceptions import APIError

        error = APIError("Service unavailable", status_code=503, operation="getDataViews")
        passed, out, _err, _cja = _run_profile_test(capsys, product=error, output_format="json")

        assert passed is False
        assert json.loads(out)["product_access"]["code"] == "product_check_failed"

    def test_a_missing_profile_in_json(self, capsys):
        passed, out, err, _cja = _run_profile_test(capsys, output_format="json", name="missing")

        result = json.loads(out)
        assert passed is False
        assert_matches_schema(result, "live-test-v1")
        assert result["problems"][0]["code"] == "profile_not_found"
        assert result["sign_in"]["ok"] is None
        assert "ERROR" in err

    def test_an_invalid_profile_name_in_json(self, capsys):
        passed, out, _err, _cja = _run_profile_test(capsys, output_format="json", name="../other")

        assert passed is False
        assert json.loads(out)["problems"][0]["code"] == "invalid_profile_name"

    def test_an_empty_profile_in_json(self, capsys):
        _profile_folder("empty").mkdir(parents=True)

        passed, out, _err, _cja = _run_profile_test(capsys, output_format="json", name="empty")

        assert passed is False
        assert json.loads(out)["problems"][0]["code"] == "no_credential"

    def test_a_profile_without_scopes_does_not_sign_in(self, capsys):
        _write_config(_profile_folder("partial") / "config.json", _without(CRED_A, "scopes"))

        passed, out, err, cja = _run_profile_test(capsys, output_format="json", name="partial")

        result = json.loads(out)
        assert passed is False
        cja.getDataViews.assert_not_called()
        assert result["problems"] == [
            {
                "code": "partial_source",
                "message": "The profile is missing: scopes. Sign-in needs all four fields.",
                "missing": ["scopes"],
            }
        ]
        assert result["sign_in"]["ok"] is None
        assert "3. Sign-in: NOT RUN." in err

    @pytest.mark.usefixtures("sign_in_ok", "clean_root_logging")
    def test_the_command_line_gives_json_with_format_json(self, capsys):
        with (
            patch("cja_auto_sdr.generator.cjapy") as cjapy_module,
            patch("cja_auto_sdr.generator._config_from_env"),
        ):
            cjapy_module.CJA.return_value.getDataViews.return_value = [{"id": "dv_1"}]
            code, out, _err = run_cli(["--profile-test", "prod", "--format", "json", "--output", "x.json"], capsys)

        assert code == 0
        assert json.loads(out)["schema"] == "adobe-credentials/v1/live-test"

    def test_the_command_line_exits_1_when_sign_in_fails(self, capsys, monkeypatch, clean_root_logging):
        monkeypatch.setattr(
            sign_in, "post_token_request", _answer(400, {"error": "invalid_scope", "error_description": "no"})
        )

        code, _out, err = run_cli(["--profile-test", "prod"], capsys)

        assert code == 1
        assert "Sign-in: FAILED (scopes_rejected)" in err


def test_the_new_command_is_reachable_from_the_generator_module(workdir, capsys):
    assert generator.show_config("config.json", output_json=True) is False
    assert json.loads(capsys.readouterr().out)["schema"] == "adobe-credentials/v1/config-check"
    assert show_config_module.show_config("config.json") is False
    assert "Result: not ready" in capsys.readouterr().out


# ==================== CHANGES AFTER THE SECOND REVIEW ====================


class TestProductErrorText:
    @pytest.fixture(autouse=True)
    def _profile(self, workdir):
        _write_config(_profile_folder("prod") / "config.json", CRED_A)

    @pytest.mark.usefixtures("sign_in_ok")
    @pytest.mark.parametrize("output_format", ["json", "table"])
    def test_a_product_error_shows_no_secret_no_token_and_no_full_client_id(self, capsys, output_format):
        error = RuntimeError(
            f"Request failed for {CRED_A['client_id']} with {CRED_A['secret']}, Authorization: Bearer stub-token-123456"
        )

        passed, out, err, _cja = _run_profile_test(capsys, product=error, output_format=output_format)

        assert passed is False
        assert "Data views: FAILED (unreachable)" in err
        assert "Request failed for aaaa****4444 with ****" in err
        for text in (out, err):
            assert CRED_A["secret"] not in text
            assert CRED_A["client_id"] not in text
            assert "stub-token-123456" not in text
        if output_format == "json":
            assert "Request failed for aaaa****4444 with ****" in json.loads(out)["product_access"]["message"]

    def test_the_message_is_cut_after_the_values_are_hidden(self):
        error = RuntimeError("x" * 190 + CRED_A["secret"])

        _code, message = profiles._product_access_failure(error, CRED_A)

        assert message.endswith("x" * 190 + "****")

    def test_a_message_without_a_credential_is_kept(self):
        assert profiles._product_access_failure(ConnectionError("network down")) == (
            "unreachable",
            "The Customer Journey Analytics call failed: network down",
        )


class TestDisabledDotenv:
    def test_the_config_check_does_not_report_the_file(self, workdir, capsys, monkeypatch):
        (_write_dotenv(workdir, CRED_A)).chmod(0o644)
        _write_config(workdir / "config.json", CRED_B)
        monkeypatch.setenv("PYTHON_DOTENV_DISABLED", "1")

        code, out, err = run_cli(["--show-config", "--format", "json"], capsys)

        report = json.loads(out)
        assert code == 0
        assert [entry["kind"] for entry in report["sources"]] == ["default_config"]
        assert report["notices"] == []
        assert report["warnings"] == []
        assert err == ""

    def test_a_lookup_gives_no_notice_about_the_file(self, workdir, capsys, monkeypatch):
        _write_dotenv(workdir, CRED_A)
        _write_config(workdir / "config.json", CRED_B)
        monkeypatch.setenv("PYTHON_DOTENV_DISABLED", "1")

        success, _source, credentials = _lookup()

        assert success is True
        assert credentials == CRED_B
        assert capsys.readouterr().err == ""


@posix_only
class TestWarningsForEveryFileThatIsRead:
    def test_a_lookup_warns_about_a_dotenv_file_that_others_can_read(self, workdir, capsys):
        path = _write_dotenv(workdir, CRED_A)
        path.chmod(0o644)

        success, source, _credentials = _lookup()

        err = capsys.readouterr().err
        assert success is True
        assert source == "Environment variables"
        assert err.count("Warning [file_readable_by_others]") == 1
        assert f"chmod 600 {path}" in err

    def test_a_lookup_does_not_warn_about_a_dotenv_file_that_gave_no_credential(self, workdir, capsys, monkeypatch):
        _set_env(monkeypatch, CRED_B)
        _write_dotenv(workdir, CRED_A).chmod(0o644)

        success, _source, credentials = _lookup()

        assert success is True
        assert credentials == CRED_B
        assert "Warning [" not in capsys.readouterr().err

    def test_a_lookup_does_not_warn_when_a_profile_is_used(self, workdir, capsys):
        _write_config(_profile_folder("prod") / "config.json", CRED_B)
        _write_dotenv(workdir, CRED_A).chmod(0o644)

        success, _source, credentials = _lookup(profile="prod")

        assert success is True
        assert credentials == CRED_B
        assert "Warning [" not in capsys.readouterr().err

    def test_config_status_warns_about_the_config_file(self, workdir, capsys):
        path = _write_config(workdir / "config.json", {**_without(CRED_A, "org_id"), "ORG_ID": CRED_A["org_id"]})
        path.chmod(0o644)

        code, out, err = run_cli(["--config-status", "--config-json"], capsys)

        assert code == 1
        assert json.loads(out)["valid"] is False
        assert err.count("Warning [file_readable_by_others]") == 1
        assert err.count("Warning [upper_case_key]") == 1

    def test_config_status_warns_about_the_dotenv_file(self, workdir, capsys):
        _write_dotenv(workdir, CRED_A).chmod(0o644)

        code, out, err = run_cli(["--config-status", "--config-json"], capsys)

        assert code == 0
        assert json.loads(out)["source_type"] == "environment"
        assert err.count("Warning [file_readable_by_others]") == 1

    def test_validate_config_warns_about_the_config_file(self, workdir, capsys):
        path = _write_config(workdir / "config.json", {**CRED_A, "SANDBOX": "dev"})
        path.chmod(0o644)

        with patch("cja_auto_sdr.generator.cjapy") as cjapy_module, patch("cja_auto_sdr.generator._config_from_env"):
            cjapy_module.CJA.return_value.getDataViews.return_value = [{"id": "dv_1"}]
            assert generator.validate_config_only("config.json") is True

        err = capsys.readouterr().err
        assert err.count("Warning [file_readable_by_others]") == 1
        assert err.count("Warning [upper_case_key]") == 1

    def test_validate_config_warns_about_the_dotenv_file(self, workdir, capsys):
        _write_dotenv(workdir, CRED_A).chmod(0o644)
        api_client._bootstrap_dotenv(logging.getLogger("dotenv"))

        with patch("cja_auto_sdr.generator.cjapy") as cjapy_module, patch("cja_auto_sdr.generator._config_from_env"):
            cjapy_module.CJA.return_value.getDataViews.return_value = [{"id": "dv_1"}]
            assert generator.validate_config_only("config.json") is True

        assert capsys.readouterr().err.count("Warning [file_readable_by_others]") == 1


class TestProfileFlagSpellings:
    @pytest.mark.parametrize(
        "argv",
        [["-p", "prod"], ["-pprod"], ["-qp", "prod"], ["--profile", "prod"], ["--profile=prod"]],
    )
    def test_every_spelling_of_the_flag_is_a_flag_profile(self, workdir, capsys, monkeypatch, argv):
        _write_config(_profile_folder("prod") / "config.json", CRED_A)
        _write_config(_profile_folder("other") / "config.json", CRED_B)
        monkeypatch.setenv("CJA_PROFILE", "other")

        code, out, _err = run_cli([*argv, "--show-config", "--format", "json"], capsys)

        report = json.loads(out)
        assert code == 0
        assert report["source"]["kind"] == "flag_profile"
        assert report["profile"] == "prod"

    def test_the_variable_alone_is_not_a_flag_profile(self, workdir, capsys, monkeypatch):
        _write_config(_profile_folder("prod") / "config.json", CRED_A)
        monkeypatch.setenv("CJA_PROFILE", "prod")

        code, out, _err = run_cli(["--show-config", "--format", "json"], capsys)

        assert code == 0
        assert json.loads(out)["source"]["kind"] == "profile_variable"

    def test_the_notice_names_the_flag_for_a_clustered_short_flag(self, workdir, capsys):
        _write_config(_profile_folder("prod") / "config.json", CRED_A)
        path = _write_config(workdir / "other.json", CRED_B)

        code, _out, err = run_cli(["-qp", "prod", "--config", str(path), "--config-status", "--config-json"], capsys)

        assert code == 0
        assert "--profile and --config-file were both given." in err

    def test_arguments_that_did_not_come_from_the_parser_read_the_command_line(self, monkeypatch):
        import argparse

        monkeypatch.setattr(sys, "argv", ["cja_auto_sdr", "-p", "prod"])
        assert generator._profile_flag_given(argparse.Namespace(profile="prod")) is True
        monkeypatch.setattr(sys, "argv", ["cja_auto_sdr"])
        assert generator._profile_flag_given(argparse.Namespace(profile="prod")) is False
        assert generator._profile_flag_given(argparse.Namespace(profile="prod", profile_given=True)) is True


class TestLogFormatInUpperCase:
    @posix_only
    @pytest.mark.parametrize("value", ["JSON", "Json"])
    def test_the_lines_are_json_records(self, workdir, capsys, monkeypatch, value):
        # setup_logging() takes LOG_FORMAT=JSON as JSON, so the lines must be JSON too.
        _write_config(workdir / "config.json", CRED_A).chmod(0o644)
        monkeypatch.setenv("LOG_FORMAT", value)

        code, _out, err = run_cli(["--show-config", "--format", "json"], capsys)

        assert code == 0
        assert _codes(_notice_records(err)) == ["file_readable_by_others"]
        assert "Warning [" not in err


class TestDebugLinesOfTheConfigCheck:
    def test_log_level_debug_names_each_unknown_key_on_stderr(self, workdir, capsys):
        _write_config(workdir / "config.json", {**CRED_A, "note": "x"})

        code, out, err = run_cli(["--show-config", "--log-level", "DEBUG"], capsys)

        assert code == 0
        assert "Ignoring unknown key 'note' in config.json" in err
        assert "Ignoring unknown key" not in out

    def test_the_debug_lines_follow_the_log_format(self, workdir, capsys):
        _write_config(workdir / "config.json", {**CRED_A, "note": "x"})

        code, out, err = run_cli(
            ["--show-config", "--format", "json", "--log-level", "DEBUG", "--log-format", "json"], capsys
        )

        records = _records(err)
        assert code == 0
        assert_matches_schema(json.loads(out), "config-check-v1")
        assert any(
            record["level"] == "DEBUG" and record["message"] == "Ignoring unknown key 'note' in config.json"
            for record in records
        )

    def test_without_log_level_debug_there_is_no_debug_line(self, workdir, capsys):
        _write_config(workdir / "config.json", {**CRED_A, "note": "x"})

        code, _out, err = run_cli(["--show-config"], capsys)

        assert code == 0
        assert err == ""

    def test_a_second_check_does_not_print_each_line_twice(self, workdir, capsys):
        _write_config(workdir / "config.json", {**CRED_A, "note": "x"})

        show_config_module.show_config("config.json", debug_lines=True)
        capsys.readouterr()
        show_config_module.show_config("config.json", debug_lines=True)

        assert capsys.readouterr().err.count("Ignoring unknown key 'note'") == 1


class TestNoticeOnlyWhereACredentialIsLookedUp:
    def test_a_profile_command_gives_no_notice(self, workdir, capsys, monkeypatch):
        _write_config(_profile_folder("prod") / "config.json", CRED_A)
        _write_config(_profile_folder("staging") / "config.json", CRED_B)
        monkeypatch.setenv("CJA_PROFILE", "prod")
        path = _write_config(workdir / "other.json", CRED_B)

        code, out, err = run_cli(["--profile-show", "staging", "--config-file", str(path)], capsys)

        assert code == 0
        assert "staging" in out
        assert "Notice [" not in err

    def test_the_profile_list_gives_no_notice(self, workdir, capsys, monkeypatch):
        _write_config(_profile_folder("prod") / "config.json", CRED_A)
        monkeypatch.setenv("CJA_PROFILE", "prod")

        code, _out, err = run_cli(["--profile-list", "--config-file", "other.json"], capsys)

        assert code == 0
        assert "Notice [" not in err

    def test_a_snapshot_listing_gives_no_notice(self, workdir, capsys, monkeypatch):
        _write_config(_profile_folder("prod") / "config.json", CRED_A)
        monkeypatch.setenv("CJA_PROFILE", "prod")

        _code, _out, err = run_cli(["--list-snapshots", "--config-file", "other.json"], capsys)

        assert "Notice [" not in err

    def test_a_command_that_looks_up_the_credential_still_gives_the_notice(self, workdir, capsys, monkeypatch):
        _write_config(_profile_folder("prod") / "config.json", CRED_A)
        monkeypatch.setenv("CJA_PROFILE", "prod")
        path = _write_config(workdir / "other.json", CRED_B)

        code, _out, err = run_cli(["--config", str(path), "--config-status", "--config-json"], capsys)

        assert code == 0
        assert err.count("Notice [profile_and_config_both_given]") == 1


# ==================== NOTICES ABOUT THE LOOKUP ORDER ====================


def _notice_lines(err: str, code: str) -> list[str]:
    return [line for line in err.splitlines() if line.startswith(f"Notice [{code}]: ")]


def _check_notices(capsys, *flags: str) -> list[dict]:
    """Run --show-config --format json and return its notices. The report holds them, not stderr."""
    _code, out, err = run_cli(["--show-config", "--format", "json", *flags], capsys)
    report = json.loads(out)
    assert_matches_schema(report, "config-check-v1")
    assert "Notice [" not in err
    return report["notices"]


@pytest.mark.usefixtures("clean_root_logging")
class TestConfigFileNotRead:
    """The environment variables beat a file named with --config-file. Release 3.15 uses the file."""

    def test_the_environment_wins_with_a_notice(self, workdir, monkeypatch, capsys):
        _set_env(monkeypatch, CRED_B)
        path = _write_config(workdir / "other.json", CRED_A)

        code, out, err = run_cli(["--config", str(path), "--config-status", "--config-json"], capsys)

        assert code == 0
        assert json.loads(out)["source"] == "Environment variables"
        lines = _notice_lines(err, "config_file_not_read")
        assert len(lines) == 1
        assert f"--config-file names {path.resolve()}, but this run uses the environment variables" in lines[0]
        assert "Release 3.15 will use the config file instead." in lines[0]
        assert_no_secret_in(out + err, [CRED_A["secret"], CRED_B["secret"]])
        assert CRED_A["client_id"] not in err
        assert CRED_B["client_id"] not in err

    def test_the_config_check_lists_the_notice(self, workdir, monkeypatch, capsys):
        _set_env(monkeypatch, CRED_B)
        path = _write_config(workdir / "other.json", CRED_A)

        notices = _check_notices(capsys, "--config-file", str(path))

        assert _codes(notices) == ["config_file_not_read"]

    def test_the_same_credential_in_the_file_gives_no_notice(self, workdir, monkeypatch, capsys):
        _set_env(monkeypatch, CRED_A)
        path = _write_config(workdir / "other.json", CRED_A)

        _code, _out, err = run_cli(["--config", str(path), "--config-status", "--config-json"], capsys)

        assert "Notice [" not in err
        assert _check_notices(capsys, "--config", str(path)) == []

    def test_a_file_that_does_not_exist_will_stop_release_3_15(self, workdir, monkeypatch, capsys):
        _set_env(monkeypatch, CRED_B)

        report = build_config_check(config_file="missing.json", config_file_given=True)

        assert report["source"]["kind"] == "environment"
        assert _codes(report["notices"]) == ["config_file_not_read"]
        assert "The file does not exist, so release 3.15 will stop with an error." in report["notices"][0]["message"]

    def test_a_partial_file_will_stop_release_3_15(self, workdir, monkeypatch):
        _set_env(monkeypatch, CRED_B)
        path = _write_config(workdir / "other.json", _without(CRED_A, "secret"))

        report = build_config_check(config_file=str(path), config_file_given=True)

        assert "The file lacks secret, so release 3.15 will stop with an error." in report["notices"][0]["message"]

    def test_the_default_config_file_gives_no_notice(self, workdir, monkeypatch, capsys):
        _set_env(monkeypatch, CRED_B)
        _write_config(workdir / "config.json", CRED_A)

        _code, _out, err = run_cli(["--config-status", "--config-json"], capsys)

        assert "Notice [" not in err

    def test_a_profile_gives_the_other_notice_only(self, workdir, monkeypatch, capsys):
        _set_env(monkeypatch, CRED_B)
        _write_config(_profile_folder("prod") / "config.json", CRED_A)
        path = _write_config(workdir / "other.json", CRED_A)

        _code, _out, err = run_cli(["-p", "prod", "--config", str(path), "--config-status", "--config-json"], capsys)

        assert "Notice [config_file_not_read]" not in err
        assert err.count("Notice [profile_and_config_both_given]") == 1

    def test_the_notice_is_a_json_record_in_agent_mode(self, workdir, monkeypatch, capsys):
        _set_env(monkeypatch, CRED_B)
        path = _write_config(workdir / "other.json", CRED_A)

        _code, _out, err = run_cli(["--config", str(path), "--config-status", "--config-json", "--agent-mode"], capsys)

        records = [record for record in _notice_records(err) if record["code"] == "config_file_not_read"]
        assert len(records) == 1
        assert records[0]["kind"] == "notice"

    def test_a_command_that_looks_up_no_credential_gives_no_notice(self, workdir, monkeypatch, capsys):
        _set_env(monkeypatch, CRED_B)
        path = _write_config(workdir / "other.json", CRED_A)

        code, _out, err = run_cli(["--profile-list", "--config", str(path)], capsys)

        assert code == 0
        assert "Notice [" not in err


@pytest.mark.usefixtures("clean_root_logging")
class TestDotenvInParentFolder:
    """The .env file of a parent folder is loaded today. Release 3.15 reads the working folder only."""

    def test_a_credential_from_a_parent_folder_gives_a_notice(self, workdir, capsys):
        dotenv_path = _write_dotenv(workdir.parent, CRED_B)

        code, out, err = run_cli(["--config-status", "--config-json"], capsys)

        assert code == 0
        assert json.loads(out)["source"] == "Environment variables"
        lines = _notice_lines(err, "dotenv_in_parent_folder")
        assert len(lines) == 1
        assert f"This run uses {dotenv_path}, which is in a parent folder of the working folder." in lines[0]
        assert "so it will not find a complete credential." in lines[0]
        assert_no_secret_in(out + err, [CRED_B["secret"]])
        assert CRED_B["client_id"] not in err

    def test_the_config_check_lists_the_notice(self, workdir, capsys):
        _write_dotenv(workdir.parent, CRED_B)
        _write_config(workdir / "config.json", _without(CRED_A, "secret"))

        notices = _check_notices(capsys)

        # The config file lacks the secret, so release 3.15 stops there.
        assert _codes(notices) == ["dotenv_in_parent_folder"]
        assert "so it will not find a complete credential." in notices[0]["message"]

    def test_the_notice_names_the_environment_variables_of_a_mix(self, workdir, monkeypatch):
        _write_dotenv(workdir.parent, _without(CRED_B, "org_id"))
        monkeypatch.setenv("ORG_ID", CRED_B["org_id"])

        report = build_config_check()

        notice = next(item for item in report["notices"] if item["code"] == "dotenv_in_parent_folder")
        assert notice["message"].startswith("This run uses the environment variables together with ")

    def test_the_same_credential_in_the_config_file_gives_no_notice(self, workdir, capsys):
        _write_dotenv(workdir.parent, CRED_B)
        _write_config(workdir / "config.json", CRED_B)

        _code, _out, err = run_cli(["--config-status", "--config-json"], capsys)

        assert "Notice [" not in err
        assert _check_notices(capsys) == []

    def test_another_credential_in_the_config_file_gives_the_differ_notice_only(self, workdir, capsys):
        _write_dotenv(workdir.parent, CRED_B)
        _write_config(workdir / "config.json", CRED_A)

        notices = _check_notices(capsys)

        assert _codes(notices) == ["dotenv_and_config_differ"]

    def test_a_dotenv_in_the_working_folder_gives_no_notice(self, workdir, capsys):
        _write_dotenv(workdir, CRED_B)

        _code, _out, err = run_cli(["--config-status", "--config-json"], capsys)

        assert "Notice [" not in err

    def test_a_file_that_sets_no_variable_gives_no_notice(self, workdir, monkeypatch, capsys):
        _write_dotenv(workdir.parent, CRED_B)
        _set_env(monkeypatch, CRED_A)

        _code, _out, err = run_cli(["--config-status", "--config-json"], capsys)

        assert "Notice [" not in err


@pytest.mark.usefixtures("clean_root_logging")
class TestDotenvSetsProfileVariable:
    """.env sets CJA_PROFILE today. Release 3.15 does not load .env into the environment."""

    @pytest.fixture
    def setup(self, workdir):
        _write_config(_profile_folder("other") / "config.json", CRED_B)
        return _write_dotenv(workdir, CRED_A, extra="CJA_PROFILE=other\n")

    def test_the_profile_is_used_with_a_notice(self, setup, capsys):
        code, out, err = run_cli(["--config-status", "--config-json"], capsys)

        assert code == 0
        assert json.loads(out)["source"] == "Profile: other"
        lines = _notice_lines(err, "dotenv_sets_profile_variable")
        assert len(lines) == 1
        assert f"{setup} sets CJA_PROFILE, so this run uses the profile other." in lines[0]
        assert f"it will use the .env file ({setup}) instead." in lines[0]
        assert_no_secret_in(out + err, [CRED_A["secret"], CRED_B["secret"]])

    def test_the_config_check_lists_the_notice(self, setup, capsys):
        assert _codes(_check_notices(capsys)) == ["dotenv_sets_profile_variable"]

    def test_the_profile_flag_gives_no_notice(self, setup, capsys):
        _code, _out, err = run_cli(["--profile", "other", "--config-status", "--config-json"], capsys)

        assert "Notice [" not in err
        assert _check_notices(capsys, "-p", "other") == []

    def test_the_same_credential_below_the_profile_gives_no_notice(self, workdir, capsys):
        _write_config(_profile_folder("other") / "config.json", CRED_A)
        _write_dotenv(workdir, CRED_A, extra="CJA_PROFILE=other\n")

        _code, _out, err = run_cli(["--config-status", "--config-json"], capsys)

        assert "Notice [" not in err

    def test_a_profile_variable_of_the_environment_gives_no_notice(self, setup, monkeypatch, capsys):
        monkeypatch.setenv("CJA_PROFILE", "other")

        _code, _out, err = run_cli(["--config-status", "--config-json"], capsys)

        assert "Notice [" not in err

    def test_a_profile_that_does_not_exist_gives_the_notice(self, workdir):
        _write_dotenv(workdir, CRED_A, extra="CJA_PROFILE=missing\n")

        report = build_config_check()

        assert _codes(report["problems"]) == ["profile_not_found"]
        assert _codes(report["notices"]) == ["dotenv_sets_profile_variable"]

    def test_a_dotenv_without_a_credential_names_the_config_file(self, workdir, capsys):
        _write_config(_profile_folder("other") / "config.json", CRED_B)
        _write_private(workdir / ".env", "CJA_PROFILE=other\n")
        path = _write_config(workdir / "config.json", CRED_A)

        report = build_config_check()

        assert f"it will use the config file ({path.resolve()}) instead." in report["notices"][0]["message"]

    def test_a_command_that_looks_up_no_credential_gives_no_notice(self, setup, capsys):
        code, _out, err = run_cli(["--profile-list"], capsys)

        assert code == 0
        assert "Notice [" not in err


def _lookup_order_codes(err: str) -> list[str]:
    codes = ("dotenv_and_config_differ", "dotenv_in_parent_folder")
    return [
        line.split("]", 1)[0].removeprefix("Notice [")
        for line in err.splitlines()
        if line.startswith("Notice [") and line.split("]", 1)[0].removeprefix("Notice [") in codes
    ]


@pytest.mark.usefixtures("clean_root_logging")
class TestParentDotenvBesideAConfigFile:
    """A .env file in a parent folder and a config file with another credential: one notice per run."""

    @pytest.fixture
    def setup(self, workdir):
        dotenv_path = _write_dotenv(workdir.parent, CRED_B)
        _write_config(workdir / "config.json", CRED_A)
        return dotenv_path

    def test_the_config_status_gives_one_notice(self, setup, capsys):
        code, out, err = run_cli(["--config-status", "--config-json"], capsys)

        assert code == 0
        assert json.loads(out)["source"] == "Environment variables"
        assert _lookup_order_codes(err) == ["dotenv_and_config_differ"]
        assert "Release 3.15 will read a .env file in the working folder only." in err
        assert_no_secret_in(out + err, [CRED_A["secret"], CRED_B["secret"]])

    def test_the_validate_config_gives_one_notice(self, setup, capsys):
        with (
            patch.object(generator.cjapy, "CJA", side_effect=ConnectionError("stubbed")),
            patch("cja_auto_sdr.generator._config_from_env"),
        ):
            _code, _out, err = run_cli(["--validate-config"], capsys)

        assert _lookup_order_codes(err) == ["dotenv_and_config_differ"]

    def test_a_command_that_runs_the_lookup_gives_one_notice(self, setup, capsys):
        with (
            patch.object(api_client.cjapy, "configure"),
            patch.object(api_client.cjapy, "CJA", side_effect=ConnectionError("stubbed")),
        ):
            _code, _out, err = run_cli(["--list-dataviews"], capsys)

        assert _lookup_order_codes(err) == ["dotenv_and_config_differ"]

    def test_the_config_check_lists_one_notice(self, setup, capsys):
        assert _codes(_check_notices(capsys)) == ["dotenv_and_config_differ"]

    @pytest.fixture
    def setup_without_scopes(self, workdir):
        # The parent .env has the three fields that this release needs and no scopes.
        _write_dotenv(workdir.parent, _without(CRED_B, "scopes"))
        _write_config(workdir / "config.json", CRED_A)

    def test_without_scopes_the_run_uses_the_parent_dotenv(self, setup_without_scopes):
        success, _source, credentials = _lookup()

        # This release uses credential B from the parent .env. Release 3.15 uses config.json (A).
        assert credentials == _without(CRED_B, "scopes")
        assert success is True

    def test_without_scopes_the_config_check_lists_one_covering_notice(self, setup_without_scopes, capsys):
        notices = _check_notices(capsys)

        assert [code for code in _codes(notices) if code != "partial_source_skipped"] == ["dotenv_and_config_differ"]
        differ = next(item for item in notices if item["code"] == "dotenv_and_config_differ")
        assert "Release 3.15 will read a .env file in the working folder only." in differ["message"]

    @pytest.mark.parametrize(
        "flags", [["--config-status", "--config-json"], ["--validate-config"], ["--list-dataviews"]]
    )
    def test_without_scopes_each_command_gives_one_covering_notice(self, setup_without_scopes, capsys, flags):
        with (
            patch.object(generator.cjapy, "CJA", side_effect=ConnectionError("stubbed")),
            patch.object(api_client.cjapy, "CJA", side_effect=ConnectionError("stubbed")),
            patch("cja_auto_sdr.generator._config_from_env"),
            patch.object(api_client.cjapy, "configure"),
        ):
            _code, _out, err = run_cli(flags, capsys)

        assert _lookup_order_codes(err) == ["dotenv_and_config_differ"]

    def test_a_dotenv_in_the_working_folder_gives_the_notice_in_the_config_status(self, workdir, capsys):
        _write_dotenv(workdir, CRED_B)
        _write_config(workdir / "config.json", CRED_A)

        _code, _out, err = run_cli(["--config-status", "--config-json"], capsys)

        assert _lookup_order_codes(err) == ["dotenv_and_config_differ"]
        assert "in the working folder only" not in err


def _write_profile_dotenv(name: str, lines: list[str]) -> Path:
    return _write_private(_profile_folder(name) / ".env", "\n".join(lines) + "\n")


@pytest.mark.usefixtures("clean_root_logging")
class TestVariableNameCase:
    """A profile .env is read with names in any case today. Release 3.15 reads only upper-case names."""

    def test_lower_case_names_give_a_notice(self, workdir, capsys):
        path = _write_profile_dotenv("low", [f"{key}={value}" for key, value in CRED_A.items()])

        code, out, err = run_cli(["-p", "low", "--config-status", "--config-json"], capsys)

        assert code == 0
        assert json.loads(out)["source"] == "Profile: low"
        lines = _notice_lines(err, "variable_name_case")
        assert len(lines) == 1
        assert f"{path} sets org_id, client_id, secret, scopes" in lines[0]
        assert "Release 3.15 will read only the names in upper case" in lines[0]
        assert_no_secret_in(out + err, [CRED_A["secret"]])
        assert CRED_A["client_id"] not in err
        assert CRED_A["org_id"] not in err

    def test_the_config_check_lists_the_notice(self, workdir, capsys):
        _write_profile_dotenv(
            "low",
            ["Org_Id=" + CRED_A["org_id"], *(f"{ENV_NAMES[k]}={CRED_A[k]}" for k in ("client_id", "secret", "scopes"))],
        )

        notices = _check_notices(capsys, "-p", "low")

        assert _codes(notices) == ["variable_name_case"]
        assert " sets Org_Id " in notices[0]["message"]

    def test_the_real_lookup_gives_the_notice_once(self, workdir, capsys):
        _write_profile_dotenv("low", [f"{key}={value}" for key, value in CRED_A.items()])

        _lookup(profile="low")
        _lookup(profile="low")

        assert capsys.readouterr().err.count("Notice [variable_name_case]") == 1

    def test_upper_case_names_give_no_notice(self, workdir, capsys):
        _write_profile_dotenv("up", [f"{ENV_NAMES[key]}={value}" for key, value in CRED_A.items()])

        _code, _out, err = run_cli(["-p", "up", "--config-status", "--config-json"], capsys)

        assert "Notice [" not in err
        assert _check_notices(capsys, "-p", "up") == []

    def test_a_name_that_gives_the_same_result_gives_no_notice(self, workdir, capsys):
        _write_config(_profile_folder("same") / "config.json", CRED_A)
        _write_profile_dotenv("same", [f"scopes={CRED_A['scopes']}"])

        _code, _out, err = run_cli(["-p", "same", "--config-status", "--config-json"], capsys)

        assert "variable_name_case" not in err

    def test_only_the_name_that_changes_the_result_is_named(self, workdir):
        _write_config(_profile_folder("mix") / "config.json", CRED_A)
        _write_profile_dotenv("mix", [f"org_id={CRED_B['org_id']}", f"scopes={CRED_A['scopes']}"])

        report = build_config_check(profile_flag="mix")

        notice = next(item for item in report["notices"] if item["code"] == "variable_name_case")
        assert " sets org_id " in notice["message"]
        assert "scopes" not in notice["message"].split(" in a case ", 1)[0]

    def test_a_partial_profile_lists_the_notice_as_the_lookup_prints_it(self, workdir, capsys):
        _write_profile_dotenv("part", [f"{key}={value}" for key, value in _without(CRED_A, "scopes").items()])

        notices = _check_notices(capsys, "-p", "part")
        _lookup(profile="part")

        assert "variable_name_case" in _codes(notices)
        assert capsys.readouterr().err.count("Notice [variable_name_case]") == 1

    def test_a_command_that_looks_up_no_credential_gives_no_notice(self, workdir, capsys):
        _write_profile_dotenv("low", [f"{key}={value}" for key, value in CRED_A.items()])

        code, _out, err = run_cli(["--profile-list"], capsys)

        assert code == 0
        assert "Notice [" not in err


class TestInstallationGuide:
    def test_the_guide_shows_the_dependencies_of_pyproject(self):
        import re
        import tomllib

        root = Path(__file__).resolve().parent.parent
        project = tomllib.loads((root / "pyproject.toml").read_text("utf-8"))
        guide = (root / "docs" / "INSTALLATION.md").read_text("utf-8")
        snippet = tomllib.loads(re.search(r"```toml\n(\[project\].*?)```", guide, re.DOTALL).group(1))

        assert snippet["project"]["dependencies"] == project["project"]["dependencies"]
        assert snippet["project"]["optional-dependencies"] == project["project"]["optional-dependencies"]
        assert snippet.get("dependency-groups") == project["dependency-groups"]


def _partial_notice_texts(capsys, *flags: str) -> tuple[str, str, dict]:
    """Return the partial_source_skipped text of a lookup on stderr, of --show-config, and its JSON record."""
    with (
        patch.object(api_client.cjapy, "configure"),
        patch.object(api_client.cjapy, "CJA", side_effect=ConnectionError("stubbed")),
    ):
        _code, _out, err = run_cli(["--list-dataviews", *flags], capsys)
        _code, _out, json_err = run_cli(["--list-dataviews", "--agent-mode", *flags], capsys)
    lines = _notice_lines(err, "partial_source_skipped")
    assert len(lines) == 1, err
    notices = [item for item in _check_notices(capsys, *flags) if item["code"] == "partial_source_skipped"]
    assert len(notices) == 1, notices
    records = [record for record in _notice_records(json_err) if record["code"] == "partial_source_skipped"]
    assert len(records) == 1
    line = lines[0].removeprefix("Notice [partial_source_skipped]: ")
    assert notices[0]["message"] == line
    assert records[0]["message"] == line
    return line, notices[0]["message"], records[0]


@pytest.mark.usefixtures("clean_root_logging")
class TestPartialSourceNoticeSaysWhatReleaseThreeFifteenDoes:
    """The last sentence of partial_source_skipped says what release 3.15 will do in the setup."""

    OLD_ENV = "Release 3.15 will report this as a partial source that lacks SCOPES."
    OLD_PARTIAL = "Release 3.15 will stop with an error instead."

    def test_the_environment_without_scopes_keeps_its_text(self, workdir, monkeypatch, capsys):
        _set_env(monkeypatch, _without(CRED_A, "scopes"))

        line, _check, _record = _partial_notice_texts(capsys)

        assert line == (
            "SCOPES is missing in the environment variables. This run uses the credential without SCOPES, "
            "so sign-in cannot start. Release 3.15 will report this as a partial source that lacks SCOPES."
        )

    def test_a_dotenv_in_the_working_folder_without_scopes_keeps_its_text(self, workdir, capsys):
        _write_dotenv(workdir, _without(CRED_A, "scopes"))

        line, _check, _record = _partial_notice_texts(capsys)

        assert line.endswith(self.OLD_ENV)

    def test_a_partial_environment_keeps_its_text(self, workdir, monkeypatch, capsys):
        monkeypatch.setenv("ORG_ID", CRED_A["org_id"])
        _write_config(workdir / "config.json", CRED_B)

        line, _check, _record = _partial_notice_texts(capsys)

        assert line.endswith("This run skips them and reads the config file. " + self.OLD_PARTIAL)

    def test_a_parent_dotenv_without_scopes(self, workdir, capsys):
        _write_dotenv(workdir.parent, _without(CRED_B, "scopes"))
        path = _write_config(workdir / "config.json", CRED_A)

        line, _check, _record = _partial_notice_texts(capsys)

        assert line.endswith(f"Release 3.15 will use the config file ({path.resolve()}) instead.")

    def test_the_environment_without_scopes_and_a_config_flag(self, workdir, monkeypatch, capsys):
        _set_env(monkeypatch, _without(CRED_B, "scopes"))
        path = _write_config(workdir / "other.json", CRED_A)

        line, _check, _record = _partial_notice_texts(capsys, "--config", str(path))

        assert line.endswith(f"Release 3.15 will use the config file ({path.resolve()}) instead.")

    def test_the_environment_mixed_with_dotenv_without_scopes(self, workdir, monkeypatch, capsys):
        monkeypatch.setenv("ORG_ID", CRED_A["org_id"])
        _write_dotenv(workdir, _without(CRED_A, "org_id", "scopes"))

        line, _check, _record = _partial_notice_texts(capsys)

        assert line.endswith(
            "Release 3.15 will report the environment variables as a partial source that lacks CLIENT_ID, SECRET, SCOPES."
        )

    def test_a_profile_without_scopes_that_dotenv_chose(self, workdir, capsys):
        _write_config(_profile_folder("other") / "config.json", _without(CRED_B, "scopes"))
        dotenv_path = _write_dotenv(workdir, CRED_A, extra="CJA_PROFILE=other\n")

        line, _check, _record = _partial_notice_texts(capsys)

        assert line.startswith("scopes is missing in the profile other.")
        assert line.endswith(f"Release 3.15 will use the .env file ({dotenv_path}) instead.")

    def test_a_profile_without_scopes_and_a_config_flag(self, workdir, capsys):
        _write_config(_profile_folder("prod") / "config.json", _without(CRED_A, "scopes"))
        path = _write_config(workdir / "other.json", CRED_B)

        line, _check, _record = _partial_notice_texts(capsys, "-p", "prod", "--config", str(path))

        assert line.endswith(
            "Release 3.15 will stop with an error, because --profile and --config-file are both given."
        )

    def test_a_profile_variable_without_scopes_and_a_config_flag(self, workdir, monkeypatch, capsys):
        _write_config(_profile_folder("prod") / "config.json", _without(CRED_A, "scopes"))
        monkeypatch.setenv("CJA_PROFILE", "prod")
        path = _write_config(workdir / "other.json", CRED_B)

        line, _check, _record = _partial_notice_texts(capsys, "--config", str(path))

        assert line.endswith(f"Release 3.15 will use the config file ({path.resolve()}) instead.")

    def test_a_profile_without_scopes_keeps_its_text(self, workdir, capsys):
        _write_config(_profile_folder("prod") / "config.json", _without(CRED_A, "scopes"))

        line, _check, _record = _partial_notice_texts(capsys, "-p", "prod")

        assert line.endswith("Release 3.15 will report this as a partial source that lacks scopes.")

    def test_a_config_file_without_scopes_below_a_partial_environment(self, workdir, monkeypatch, capsys):
        monkeypatch.setenv("ORG_ID", CRED_B["org_id"])
        _write_config(workdir / "config.json", _without(CRED_A, "scopes"))

        with (
            patch.object(api_client.cjapy, "configure"),
            patch.object(api_client.cjapy, "CJA", side_effect=ConnectionError("stubbed")),
        ):
            _code, _out, err = run_cli(["--list-dataviews"], capsys)

        lines = _notice_lines(err, "partial_source_skipped")
        scopes_line = next(line for line in lines if "scopes is missing in the config file" in line)
        assert scopes_line.endswith(
            "Release 3.15 will read the environment variables instead and report it as a partial source "
            "that lacks CLIENT_ID, SECRET, SCOPES."
        )

    def test_a_partial_environment_from_a_parent_dotenv(self, workdir, capsys):
        _write_dotenv(workdir.parent, {"org_id": CRED_B["org_id"]})
        path = _write_config(workdir / "config.json", CRED_A)

        line, _check, _record = _partial_notice_texts(capsys)

        assert line.endswith(
            f"Release 3.15 will not use them, and it will also use the config file ({path.resolve()})."
        )

    def test_a_partial_environment_and_a_config_flag(self, workdir, monkeypatch, capsys):
        monkeypatch.setenv("ORG_ID", CRED_B["org_id"])
        path = _write_config(workdir / "other.json", CRED_A)

        line, _check, _record = _partial_notice_texts(capsys, "--config", str(path))

        assert line.endswith(
            f"Release 3.15 will not use them, and it will also use the config file ({path.resolve()})."
        )

    def test_no_text_shows_a_secret(self, workdir, monkeypatch, capsys):
        _set_env(monkeypatch, _without(CRED_B, "scopes"))
        path = _write_config(workdir / "other.json", CRED_A)

        line, check, record = _partial_notice_texts(capsys, "--config", str(path))

        assert_no_secret_in(line + check + json.dumps(record), [CRED_A["secret"], CRED_B["secret"]])
        assert CRED_B["client_id"] not in line


class TestKnownDifferencesOfLevel2:
    """known-differences.json lists the gaps of Levels 1 and 2 that release 3.14.0 keeps."""

    @staticmethod
    def _entry(rule: str) -> dict:
        known = json.loads((Path(__file__).resolve().parent.parent / "known-differences.json").read_text("utf-8"))
        return next(item for item in known["differences"] if item["rule"] == rule)

    def test_a_damaged_profile_file_beside_a_dotenv_is_listed(self):
        entry = self._entry("L2.4")

        assert entry["planned"] == "3.15.0"
        assert "profile_config_not_read" in entry["summary"]
        assert "cases" not in entry

    def test_names_in_any_case_in_a_profile_dotenv_are_listed(self):
        entry = self._entry("L2.2")

        assert entry["planned"] == "3.15.0"
        assert "variable_name_case" in entry["summary"]
        assert "cases" not in entry

    def test_the_old_json_of_the_config_status_is_listed(self):
        entry = self._entry("L1.1")

        assert "--config-json" in entry["summary"]
        assert "scripts that read it keep working" in entry["summary"]
        assert entry["decision"] is True
        assert "planned" not in entry
        assert "cases" not in entry


# ==================== A VALUE IN .ENV THAT IS FILLED IN ====================


@pytest.mark.usefixtures("clean_root_logging")
class TestDotenvValueReplaced:
    """Until release 3.15 applies rule L3.4, a value in .env with ${NAME} is filled in, with a notice."""

    @pytest.fixture
    def dotenv_with_a_name(self, workdir, monkeypatch):
        monkeypatch.setenv("EXTRA_SCOPE", "additional_info.projectedProductContext")
        cred = {**CRED_A, "scopes": "openid,AdobeID,${EXTRA_SCOPE}"}
        return _write_dotenv(workdir, cred)

    def test_a_command_that_looks_up_the_credential_prints_the_notice(self, dotenv_with_a_name, capsys):
        code, _out, err = run_cli(["--config-status", "--config-json"], capsys)

        assert code == 0
        lines = [line for line in err.splitlines() if line.startswith("Notice [dotenv_value_replaced]: ")]
        assert len(lines) == 1
        assert f"{dotenv_with_a_name} holds ${{NAME}} in the value of SCOPES." in lines[0]
        assert "Release 3.15 will read each value in .env as written." in lines[0]
        # The run still uses the value that python-dotenv filled in.
        assert os.environ["SCOPES"] == "openid,AdobeID,additional_info.projectedProductContext"

    @pytest.mark.parametrize("flags", [["--agent-mode"], ["--log-format", "json"]], ids=["agent-mode", "log-format"])
    def test_the_notice_is_a_json_log_record_with_json_logs(self, dotenv_with_a_name, capsys, flags):
        _code, _out, err = run_cli(["--config-status", "--config-json", *flags], capsys)

        assert "Notice [" not in err
        records = [record for record in _notice_records(err) if record["code"] == "dotenv_value_replaced"]
        assert len(records) == 1
        assert records[0]["kind"] == "notice"
        assert records[0]["level"] == "WARNING"
        assert "in the value of SCOPES" in records[0]["message"]

    def test_the_config_check_lists_the_notice(self, dotenv_with_a_name, capsys):
        code, out, err = run_cli(["--show-config", "--format", "json"], capsys)

        report = json.loads(out)
        assert code == 0
        assert_matches_schema(report, "config-check-v1")
        assert report["credential"]["scopes"] == "openid,AdobeID,additional_info.projectedProductContext"
        notice = next(item for item in report["notices"] if item["code"] == "dotenv_value_replaced")
        assert "in the value of SCOPES" in notice["message"]
        # The report holds the notice, so it is not printed on stderr as well.
        assert "Notice [" not in err

    def test_the_text_config_check_lists_the_notice(self, dotenv_with_a_name, capsys):
        _code, out, _err = run_cli(["--show-config"], capsys)

        assert "  - [dotenv_value_replaced] " in out

    def test_a_name_that_is_not_set_becomes_empty_text_with_the_notice(self, workdir, capsys):
        _write_dotenv(workdir, {**CRED_A, "scopes": "openid,AdobeID,${EXTRA_SCOPE}"})

        report = build_config_check()

        assert report["credential"]["scopes"] == "openid,AdobeID,"
        assert "dotenv_value_replaced" in _codes(report["notices"])

    def test_a_value_without_a_name_gives_no_notice(self, workdir, capsys):
        _write_dotenv(workdir, CRED_A)

        _code, out, err = run_cli(["--show-config", "--format", "json"], capsys)
        _code, _out, status_err = run_cli(["--config-status", "--config-json"], capsys)

        assert "dotenv_value_replaced" not in _codes(json.loads(out)["notices"])
        assert "dotenv_value_replaced" not in err + status_err

    def test_a_name_without_braces_is_not_filled_in_and_gives_no_notice(self, workdir, monkeypatch):
        monkeypatch.setenv("EXTRA_SCOPE", "additional_info.projectedProductContext")
        _write_dotenv(workdir, {**CRED_A, "scopes": "openid,AdobeID,$EXTRA_SCOPE"})

        report = build_config_check()

        assert report["credential"]["scopes"] == "openid,AdobeID,$EXTRA_SCOPE"
        assert "dotenv_value_replaced" not in _codes(report["notices"])

    def test_a_variable_that_was_already_set_gives_no_notice(self, dotenv_with_a_name, monkeypatch):
        # The file does not set SCOPES, so nothing from the file is filled in.
        monkeypatch.setenv("SCOPES", CRED_B["scopes"])

        report = build_config_check()

        assert report["credential"]["scopes"] == CRED_B["scopes"]
        assert "dotenv_value_replaced" not in _codes(report["notices"])

    def test_a_command_that_looks_up_no_credential_gives_no_notice(self, dotenv_with_a_name, capsys):
        code, _out, err = run_cli(["--profile-list"], capsys)

        assert code == 0
        assert "dotenv_value_replaced" not in err

    @pytest.mark.parametrize("flags", [[], ["--agent-mode"]], ids=["text", "agent-mode"])
    def test_the_notice_shows_no_part_of_a_secret(self, workdir, monkeypatch, capsys, flags):
        monkeypatch.setenv("OTHER_SECRET", CRED_B["secret"])
        _write_dotenv(workdir, {**CRED_A, "secret": "${OTHER_SECRET}"})

        _code, out, err = run_cli(["--config-status", "--config-json", *flags], capsys)
        _code, check_out, check_err = run_cli(["--show-config", "--format", "json"], capsys)

        assert "in the value of SECRET." in err
        assert "dotenv_value_replaced" in _codes(json.loads(check_out)["notices"])
        assert_no_secret_in(out + err + check_out + check_err, [CRED_B["secret"]])

    def test_the_names_come_from_the_record_of_the_load(self, dotenv_with_a_name):
        credential_notices.bootstrap_dotenv(logging.getLogger("test_credentials_standard"))

        assert credential_notices.dotenv_replaced_names() == ["SCOPES"]
        assert credential_notices.notice_dotenv_values_replaced() is True
        assert credential_notices.notice_dotenv_values_replaced() is False

    def test_no_dotenv_file_gives_no_names(self, workdir):
        assert credential_notices.dotenv_replaced_names() == []
        assert credential_notices.notice_dotenv_values_replaced() is False


# ==================== THE FINAL CASES OF VERSION 1 ====================


class TestSourceWithoutScopes:
    """Until rule L3.2 applies, a source with no scopes is used and gives a notice."""

    def test_the_environment_without_scopes_is_used_with_a_notice(self, workdir, monkeypatch, capsys):
        _set_env(monkeypatch, _without(CRED_A, "scopes"))
        _write_config(workdir / "config.json", CRED_B)

        success, source, credentials = _lookup()

        # The lookup picks the same source as before.
        assert success is True
        assert source == "Environment variables"
        assert credentials == _without(CRED_A, "scopes")
        err = capsys.readouterr().err
        assert err.count("Notice [partial_source_skipped]") == 1
        assert (
            "Notice [partial_source_skipped]: SCOPES is missing in the environment variables. This run uses the "
            "credential without SCOPES, so sign-in cannot start. Release 3.15 will report this as a partial "
            "source that lacks SCOPES.\n"
        ) in err

    def test_a_profile_without_scopes_names_the_field(self, workdir, capsys):
        _write_config(_profile_folder("prod") / "config.json", _without(CRED_A, "scopes"))

        success, _source, credentials = _lookup(profile="prod")

        assert success is True
        assert credentials == _without(CRED_A, "scopes")
        assert "scopes is missing in the profile prod." in capsys.readouterr().err

    def test_a_config_file_without_scopes_names_the_field(self, workdir, capsys):
        path = _write_config(workdir / "config.json", _without(CRED_A, "scopes"))

        success, _source, _credentials = _lookup()

        assert success is True
        assert f"scopes is missing in the config file {path.resolve()}." in capsys.readouterr().err

    def test_a_complete_credential_gives_no_notice(self, workdir, capsys):
        _write_config(workdir / "config.json", CRED_A)

        _lookup()

        assert "Notice [" not in capsys.readouterr().err

    @pytest.mark.usefixtures("clean_root_logging")
    def test_the_notice_is_a_json_log_record_that_names_the_field(self, workdir, monkeypatch, capsys):
        _set_env(monkeypatch, _without(CRED_A, "scopes"))
        credential_notices.set_json_log_lines(True)

        _lookup()

        # Only the JSON lines are read, as in TestLinesAsJsonLogRecords.
        json_lines = "\n".join(line for line in capsys.readouterr().err.splitlines() if line.startswith("{"))
        records = [record for record in _notice_records(json_lines) if record["code"] == "partial_source_skipped"]
        assert len(records) == 1
        assert records[0]["kind"] == "notice"
        assert records[0]["missing"] == ["scopes"]
        assert "SCOPES is missing in the environment variables." in records[0]["message"]

    def test_the_skipped_partial_environment_names_its_fields_in_a_json_record(self, workdir, monkeypatch, capsys):
        credential_notices.set_json_log_lines(True)

        emit_notice("partial_source_skipped", "Missing: SECRET.", missing=["secret"])

        record = _notice_records(capsys.readouterr().err)[0]
        assert record["missing"] == ["secret"]

    def test_a_notice_without_missing_fields_has_no_missing_key(self, capsys):
        credential_notices.set_json_log_lines(True)

        emit_notice("mixed_sources", "The message.")

        assert "missing" not in _notice_records(capsys.readouterr().err)[0]

    @pytest.mark.parametrize(
        ("build", "field", "where"),
        [
            (lambda work, mp: _set_env(mp, _without(CRED_A, "scopes")), "SCOPES", "the environment variables"),
            (
                lambda work, mp: _write_config(_profile_folder("prod") / "config.json", _without(CRED_A, "scopes")),
                "scopes",
                "the profile prod",
            ),
            (
                lambda work, mp: _write_config(work / "config.json", _without(CRED_A, "scopes")),
                "scopes",
                "the config file",
            ),
        ],
        ids=["environment", "profile", "config file"],
    )
    def test_the_config_check_lists_the_notice_and_the_problem(self, workdir, monkeypatch, build, field, where):
        build(workdir, monkeypatch)
        profile = "prod" if where == "the profile prod" else None

        report = build_config_check(profile_flag=profile)

        assert report["ok"] is False
        assert _codes(report["problems"]) == ["partial_source"]
        notices = [notice for notice in report["notices"] if notice["code"] == "partial_source_skipped"]
        assert len(notices) == 1
        assert notices[0]["missing"] == ["scopes"]
        assert notices[0]["message"].startswith(f"{field} is missing in {where}")
        assert "[partial_source_skipped] " in render_config_check(report)

    def test_a_source_that_lacks_more_than_scopes_gives_no_such_notice(self, workdir):
        _write_config(workdir / "config.json", _without(CRED_A, "secret", "scopes"))

        report = build_config_check()

        assert report["notices"] == []


class TestFileUnreadableInTheLiveTest:
    def test_a_profile_file_that_is_not_json(self, workdir, capsys):
        path = _write_private(_profile_folder("prod") / "config.json", '{"org_id": ')

        passed, out, err, cja = _run_profile_test(capsys, output_format="json")

        result = json.loads(out)
        assert passed is False
        assert_matches_schema(result, "live-test-v1")
        assert _codes(result["problems"]) == ["file_unreadable"]
        assert f"{path} is not valid JSON" in result["problems"][0]["message"]
        assert result["sign_in"]["ok"] is None
        cja.getDataViews.assert_not_called()
        assert "ERROR" in err

    @pytest.mark.usefixtures("sign_in_ok")
    def test_a_profile_file_that_is_not_json_beside_a_dotenv_warns_and_still_runs(self, workdir, capsys):
        folder = _profile_folder("prod")
        _write_private(folder / "config.json", "[]")
        _write_dotenv(folder, CRED_A)

        passed, out, err, _cja = _run_profile_test(capsys, product=[], output_format="json")

        assert passed is True
        assert json.loads(out)["ok"] is True
        assert err.count("Warning [profile_config_not_read]") == 1


def _cjapy_that_signs_in_again(monkeypatch, status: int | None, body: bytes = b"") -> object:
    """Return a factory of real cjapy clients whose own sign-in gets *status* and *body*.

    cjapy asks the sign-in service for a token when the client is created. None is a
    connection error. No request leaves the process.
    """
    real_client = cjapy.CJA
    config = {
        **cjapy.config.config_object,
        "org_id": CRED_A["org_id"],
        "client_id": CRED_A["client_id"],
        "secret": CRED_A["secret"],
        "scopes": CRED_A["scopes"],
        "token": "",
        "date_limit": 0,
        "oauthTokenEndpoint": "https://sign-in.invalid/ims/token/v3",
    }

    def _post(url, *_args, **_kwargs):
        if status is None:
            raise requests.ConnectionError("stubbed connection error")
        response = requests.Response()
        response.status_code = status
        response._content = body
        response.url = url
        return response

    monkeypatch.setattr(cjapy.connector.requests, "post", _post)
    return lambda *_args, **_kwargs: real_client(config_object=config)


def _run_profile_test_signing_in_again(capsys, factory, output_format="json"):
    with (
        patch.object(generator.cjapy, "CJA", side_effect=factory),
        patch("cja_auto_sdr.generator._config_from_env"),
    ):
        passed = profiles.test_profile("prod", output_format=output_format)
    captured = capsys.readouterr()
    return passed, captured.out, captured.err


@pytest.mark.usefixtures("sign_in_ok")
class TestSignInAgainInTheProductStep:
    """cjapy signs in again when the tool creates its client for the data views call."""

    @pytest.fixture(autouse=True)
    def _profile(self, workdir):
        _write_config(_profile_folder("prod") / "config.json", CRED_A)

    @pytest.mark.parametrize(
        ("status", "body"),
        [
            (400, b'{"error": "invalid_client", "error_description": "invalid client_secret parameter"}'),
            (401, b'{"error_code": "401013", "message": "Oauth token is not valid"}'),
            (503, b'{"error_code": "503", "message": "Service unavailable"}'),
            (429, b'{"error_code": "429050", "message": "Too many requests"}'),
        ],
    )
    def test_an_answer_without_a_token_is_a_failed_check(self, monkeypatch, capsys, status, body):
        factory = _cjapy_that_signs_in_again(monkeypatch, status, body)

        passed, out, err = _run_profile_test_signing_in_again(capsys, factory)

        result = json.loads(out)
        assert passed is False
        assert_matches_schema(result, "live-test-v1")
        assert result["sign_in"]["ok"] is True
        assert result["product_access"]["code"] == "product_check_failed"
        message = result["product_access"]["message"]
        assert message.startswith("Sign-in worked, but the tool could not sign in again for the data views call. ")
        assert "Adobe's sign-in service gave no token. Its answer: {" in message
        assert "OAuth response missing required fields" not in message
        assert_no_secret_in(out + err, [CRED_A["secret"]])

    def test_no_answer_is_unreachable(self, monkeypatch, capsys):
        factory = _cjapy_that_signs_in_again(monkeypatch, None)

        passed, out, _err = _run_profile_test_signing_in_again(capsys, factory)

        result = json.loads(out)
        assert passed is False
        assert result["product_access"]["code"] == "unreachable"
        assert result["product_access"]["message"].startswith(
            "Sign-in worked, but the tool could not sign in again for the data views call, because no answer "
            "came from Adobe's sign-in service (stubbed connection error)."
        )

    def test_an_answer_that_is_not_json_is_a_failed_check(self, monkeypatch, capsys):
        factory = _cjapy_that_signs_in_again(monkeypatch, 503, b"<html>service unavailable</html>")

        passed, out, _err = _run_profile_test_signing_in_again(capsys, factory)

        product = json.loads(out)["product_access"]
        assert passed is False
        assert product["code"] == "product_check_failed"
        assert "Adobe's sign-in service gave an answer that the tool could not read." in product["message"]

    @pytest.mark.parametrize(
        "body",
        [b"{}", b'{"expires_in": 86399}', b"<html>sign in to the network</html>"],
        ids=["empty", "no-token", "not-json"],
    )
    def test_http_200_with_no_token_is_unreachable(self, monkeypatch, capsys, body):
        # Rule L2.5: the sign-in step gives unreachable for this answer, so the product step does too.
        factory = _cjapy_that_signs_in_again(monkeypatch, 200, body)

        passed, out, err = _run_profile_test_signing_in_again(capsys, factory)

        result = json.loads(out)
        assert passed is False
        assert_matches_schema(result, "live-test-v1")
        assert result["sign_in"]["ok"] is True
        assert result["product_access"]["code"] == "unreachable"
        assert result["product_access"]["message"].startswith(
            "Sign-in worked, but the tool could not sign in again for the data views call, because the answer "
            "was HTTP 200 with no token, so it did not come from Adobe's sign-in service."
        )
        assert_no_secret_in(out + err, [CRED_A["secret"]])

    def test_http_200_with_a_token_and_a_later_failure_is_not_unreachable(self, monkeypatch, capsys):
        body = json.dumps({"access_token": "stub-access-value", "expires_in": 86399}).encode()
        factory = _cjapy_that_signs_in_again(monkeypatch, 200, body)

        def _fails_after_the_token(*args, **kwargs):
            factory(*args, **kwargs)
            raise RuntimeError("stubbed failure after the token")

        passed, out, err = _run_profile_test_signing_in_again(capsys, _fails_after_the_token)

        product = json.loads(out)["product_access"]
        assert passed is False
        assert product["code"] == "product_check_failed"
        assert "HTTP 200 with no token" not in product["message"]
        assert "stub-access-value" not in out + err

    def test_the_record_holds_no_token(self, monkeypatch):
        response = requests.Response()
        response.status_code = 200
        response._content = json.dumps({"access_token": "stub-access-value", "expires_in": 1}).encode()
        monkeypatch.setattr(requests, "post", lambda *_a, **_k: response)
        answer = profiles._ProductAnswer()

        with profiles._record_sign_in_again_status(answer):
            cjapy.connector.requests.post("https://sign-in.invalid")

        assert answer.status == 200
        assert answer.token_received is True
        assert "stub-access-value" not in repr(vars(answer))

    def test_other_code_keeps_its_requests_post(self, monkeypatch):
        stub = MagicMock()
        monkeypatch.setattr(requests, "post", stub)
        answer = profiles._ProductAnswer()

        with profiles._record_sign_in_again_status(answer):
            assert requests.post is stub

        assert cjapy.connector.requests is requests

    def test_the_connector_gets_its_requests_back_when_the_client_fails(self, monkeypatch, capsys):
        factory = _cjapy_that_signs_in_again(monkeypatch, 200, b"{}")

        _run_profile_test_signing_in_again(capsys, factory)

        assert cjapy.connector.requests is requests

    def test_the_connector_gets_its_requests_back_when_the_block_raises(self):
        answer = profiles._ProductAnswer()

        raised = False
        try:
            with profiles._record_sign_in_again_status(answer):
                assert cjapy.connector.requests is not requests
                raise RuntimeError("stubbed")
        except RuntimeError:
            raised = True

        assert raised
        assert cjapy.connector.requests is requests

    def test_adobes_answer_is_cut_to_200_characters_after_the_secret_is_removed(self, monkeypatch, capsys):
        description = "x" * 150 + CRED_A["secret"] + "y" * 300
        body = json.dumps({"error": "e", "error_description": description}).encode()
        factory = _cjapy_that_signs_in_again(monkeypatch, 400, body)

        _passed, out, err = _run_profile_test_signing_in_again(capsys, factory)

        message = json.loads(out)["product_access"]["message"]
        adobe = message.split("Its answer: ", 1)[1].removesuffix(" Wait a few minutes and try again.")
        assert len(adobe) == 200
        assert "x" * 150 + "****" in adobe
        assert_no_secret_in(out + err, [CRED_A["secret"]])

    def test_the_text_output_has_no_hints_about_access(self, monkeypatch, capsys):
        factory = _cjapy_that_signs_in_again(monkeypatch, 401, b'{"error": "invalid_token"}')

        passed, out, err = _run_profile_test_signing_in_again(capsys, factory, output_format="table")

        assert passed is False
        assert "Data views: FAILED (product_check_failed)" in err
        assert "could not sign in again" in err
        assert "Common issues:" not in out
        assert "Hint:" not in out

    def test_an_error_after_the_client_exists_is_not_a_second_sign_in(self, capsys):
        passed, out, _err, _cja = _run_profile_test(
            capsys, product=ConnectionError("network down"), output_format="json"
        )

        product = json.loads(out)["product_access"]
        assert passed is False
        assert product["code"] == "unreachable"
        assert "sign in again" not in product["message"]
