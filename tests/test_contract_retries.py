"""An error answer of the API is an error for the retry code, the circuit breaker and the log.

The answers go through the real ``cjapy`` client, because its error bodies are what the tool sees.
"""

from __future__ import annotations

import itertools
import logging
from collections.abc import Callable, Iterator
from typing import Any

import cjapy
import pytest

from cja_auto_sdr.api.client import _config_from_env, initialize_cja
from cja_auto_sdr.api.resilience import CircuitBreaker, make_api_call_with_retry, retry_with_backoff
from cja_auto_sdr.core.constants import RETRYABLE_STATUS_CODES, UPSTREAM_ADAPTER_STATUS_CODES
from tests.contract_harness import CREDENTIALS, DV_ID, FakeAdobe, Workspace, healthy_org

STATUS_CODES = sorted(
    {400, 401, 403, 404, 408, 409, 422, 500, 501} | RETRYABLE_STATUS_CODES | UPSTREAM_ADAPTER_STATUS_CODES
)
BODIES: dict[str, Callable[[int], Any]] = {
    "statusCode": lambda status: {"statusCode": status, "message": "injected failure"},
    "statusCode as text": lambda status: {"statusCode": str(status), "message": "injected failure"},
    "status": lambda status: {"status": status, "title": "injected failure"},
    "nested": lambda status: {"error": {"statusCode": status, "message": "injected failure"}},
    "no status": lambda _status: {"errorCode": "injected_failure", "message": "injected failure"},
    "HTML": lambda status: f"<html><title>{status}</title></html>",
}
STATUS_IS_LOST = {"no status", "HTML"}
"""cjapy gives only the parsed body, so the retry code cannot see the status of these answers.

They count as a success for the breaker. The callers judge the body and report the failure.
"""
ATTEMPTS = 3


@pytest.fixture
def workspace(tmp_path, monkeypatch) -> Workspace:
    workspace = Workspace.create(tmp_path)
    monkeypatch.chdir(workspace.root)
    monkeypatch.setenv("MAX_RETRIES", str(ATTEMPTS - 1))
    monkeypatch.setenv("RETRY_BASE_DELAY", "0")
    return workspace


def _answers() -> Iterator[tuple[int, str, FakeAdobe]]:
    for status, (shape, body) in itertools.product(STATUS_CODES, BODIES.items()):
        org = healthy_org()
        org.failures = {r"/data/": {"status": status, "body": body(status)}}
        yield status, shape, FakeAdobe(org)


class _Call:
    """An API call that has a network error first, so that the answer after it counts as a recovery."""

    __name__ = "getDataView"

    def __init__(self, answer: Any):
        self.answer, self.attempts = answer, 0

    def __call__(self) -> Any:
        self.attempts += 1
        if self.attempts == 1:
            raise ConnectionError("injected network error")
        return self.answer


def _observe(run: Callable[[_Call], Any], answer: Any, caplog: pytest.LogCaptureFixture) -> tuple[str, int, bool]:
    """The outcome, the number of attempts, and whether the log says that the call succeeded."""
    call = _Call(answer)
    caplog.clear()
    try:
        outcome = "returned" if run(call) is answer else "returned something else"
    except Exception as error:
        outcome = type(error).__name__
    return outcome, call.attempts, "succeeded" in caplog.text


def test_retry_code_breaker_and_log_agree_about_each_answer(workspace, caplog):
    caplog.set_level(logging.DEBUG)
    _config_from_env(dict(CREDENTIALS), logging.getLogger(__name__))
    problems = []
    for status, shape, adobe in _answers():
        with adobe.installed():
            answer = cjapy.CJA().getDataView(DV_ID)
        breaker = CircuitBreaker()
        function = _observe(lambda call, b=breaker: make_api_call_with_retry(call, circuit_breaker=b), answer, caplog)
        decorator = _observe(lambda call: retry_with_backoff(ATTEMPTS - 1, 0)(call)(), answer, caplog)
        failures = breaker.get_statistics()["total_failures"]

        known = shape not in STATUS_IS_LOST
        if known and status in RETRYABLE_STATUS_CODES:
            # Only the function retries these. See docs/RESILIENCE_LAYERING.md.
            wanted, wanted_failures = ("RetryableHTTPError", ATTEMPTS, False), 1
            decorator_wanted = ("returned", 2, True)
        else:
            failed = known and status in UPSTREAM_ADAPTER_STATUS_CODES
            wanted, wanted_failures = ("returned", 2, not failed), int(failed)
            decorator_wanted = wanted
        for name, seen, expected in (
            ("make_api_call_with_retry", function, wanted),
            ("retry_with_backoff", decorator, decorator_wanted),
            ("the circuit breaker", failures, wanted_failures),
        ):
            if seen != expected:
                problems.append(f"status {status}, body with {shape}: {name} gave {seen}, and not {expected}")
    assert not problems, (
        "The (outcome, attempts, success in the log) of both retry functions and the failures of the breaker must "
        "follow from the status. Read it with _extract_http_status_code_from_result():\n" + "\n".join(problems)
    )


def _error_body(cja: cjapy.CJA, **_options: Any) -> Any:
    """``getDataViews`` of a cjapy that hands over an error body, as its ``getDataView`` does."""
    return cja.getDataView(DV_ID)


@pytest.mark.parametrize("client", ["raises", "returns the body"])
def test_the_connection_test_reports_no_success_for_an_error_answer(client, workspace, caplog, monkeypatch):
    """The cjapy of today raises a KeyError for an error body. An update may change that without notice."""
    caplog.set_level(logging.DEBUG)
    with FakeAdobe(healthy_org()).installed():
        assert initialize_cja("config.json") is not None
    assert "connection successful!" in caplog.text, "This text is what the loop below looks for."
    if client == "returns the body":
        monkeypatch.setattr(cjapy.CJA, "getDataViews", _error_body)
    problems = []
    for status, shape, adobe in _answers():
        caplog.clear()
        with adobe.installed():
            initialize_cja("config.json")
        if "successful!" in caplog.text or not any(record.levelno >= logging.WARNING for record in caplog.records):
            problems.append(f"status {status}, body with {shape}")
    assert not problems, "The connection test must log a warning, and no success, for:\n" + "\n".join(problems)
