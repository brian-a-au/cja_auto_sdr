"""The form check of the credential values, and the access to the sample file."""

from __future__ import annotations

import json
import os
import shutil

import pytest

from cja_auto_sdr.core.config_validation import ConfigValidator
from tests.contract_harness import Workspace, run_cli

SECRET = "short-secret"
WRONG = {"org_id": "ABC123DEF456", "client_id": "abc123", "secret": SECRET, "scopes": "openid"}
RIGHT = {"org_id": "ABC123DEF456@AdobeOrg", "client_id": "1" * 32, "secret": "p8e-" + "x" * 20, "scopes": "openid"}
MESSAGES = ("is missing '@AdobeOrg' suffix", "CLIENT_ID appears too short", "SECRET appears too short")


def _workspace(tmp_path, credential):
    workspace = Workspace.create(tmp_path)
    path = workspace.root / "form.json"
    path.write_text(json.dumps(credential), encoding="utf-8")
    path.chmod(0o600)
    return workspace


@pytest.mark.parametrize("command", ["--show-config", "--validate-config"])
def test_a_wrong_form_gives_a_warning_and_the_run_goes_on(tmp_path, command):
    result = run_cli([command, "--config-file", "form.json"], _workspace(tmp_path, WRONG))
    assert result.exit_code == 0
    for message in MESSAGES:
        assert result.stdout.count(message) == 1
        assert message not in result.stderr
    assert SECRET not in result.stdout + result.stderr


@pytest.mark.parametrize("command", ["--show-config", "--validate-config"])
def test_a_right_form_gives_no_warning(tmp_path, command):
    result = run_cli([command, "--config-file", "form.json"], _workspace(tmp_path, RIGHT))
    assert result.exit_code == 0
    assert "Values that may be wrong" not in result.stdout
    assert not any(message in result.stdout for message in MESSAGES)


def test_the_json_report_keeps_the_shape_of_the_standard(tmp_path):
    result = run_cli(["--show-config", "--config-json", "--config-file", "form.json"], _workspace(tmp_path, WRONG))
    report = json.loads(result.stdout)
    assert report["ok"] is True
    assert report["warnings"] == []
    assert "form" not in " ".join(report)


def test_a_missing_field_is_not_checked():
    assert ConfigValidator.form_issues({"org_id": RIGHT["org_id"]}) == []


@pytest.mark.skipif(os.name == "nt", reason="Windows has no file modes")
@pytest.mark.parametrize("exists", [False, True])
def test_only_the_user_can_read_the_sample_file_and_its_copy(tmp_path, exists):
    workspace = Workspace.create(tmp_path)
    sample = workspace.root / "config.sample.json"
    if exists:
        sample.write_text("{}", encoding="utf-8")
        sample.chmod(0o644)
    assert run_cli(["--sample-config"], workspace).exit_code == 0
    copy = shutil.copy(sample, workspace.root / "config.json")
    assert sample.stat().st_mode & 0o777 == 0o600
    assert os.stat(copy).st_mode & 0o777 == 0o600
