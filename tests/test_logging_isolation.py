"""The logging state that a test changes is put back for the next test.

These tests call the functions that the autouse fixture in conftest.py uses.
"""

import io
import logging

import pytest

from cja_auto_sdr.core.logging import setup_logging
from tests.logging_isolation import restore_logging_state, snapshot_logging_state


@pytest.fixture
def named_logger():
    logger = logging.getLogger("test_logging_isolation.named")
    yield logger
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
    logger.setLevel(logging.NOTSET)
    logger.propagate = True
    logger.disabled = False


def test_a_handler_on_a_closed_stream_is_removed_and_closed(named_logger):
    saved = snapshot_logging_state()
    stream = io.StringIO()
    root_handler = logging.StreamHandler(stream)
    named_handler = logging.StreamHandler(stream)
    logging.root.addHandler(root_handler)
    named_logger.addHandler(named_handler)
    stream.close()

    restore_logging_state(saved)

    assert root_handler not in logging.root.handlers
    assert named_handler not in named_logger.handlers


def test_a_handler_that_the_test_removed_is_put_back(named_logger):
    handler = logging.NullHandler()
    named_logger.addHandler(handler)
    saved = snapshot_logging_state()
    named_logger.removeHandler(handler)

    restore_logging_state(saved)

    assert named_logger.handlers == [handler]


def test_level_propagate_and_disabled_are_put_back(named_logger):
    root_level = logging.root.level
    named_logger.setLevel(logging.ERROR)
    saved = snapshot_logging_state()
    logging.root.setLevel(logging.DEBUG)
    named_logger.setLevel(logging.INFO)
    named_logger.propagate = False
    named_logger.disabled = True

    restore_logging_state(saved)

    assert logging.root.level == root_level
    assert named_logger.level == logging.ERROR
    assert named_logger.propagate is True
    assert named_logger.disabled is False


def test_a_logger_made_after_the_snapshot_gets_the_state_of_a_new_logger():
    saved = snapshot_logging_state()
    logger = logging.getLogger("test_logging_isolation.made_later")
    logger.addHandler(logging.StreamHandler(io.StringIO()))
    logger.setLevel(logging.WARNING)
    logger.propagate = False
    logger.disabled = True

    restore_logging_state(saved)

    assert logger.handlers == []
    assert logger.level == logging.NOTSET
    assert logger.propagate is True
    assert logger.disabled is False


def test_logging_disable_is_put_back():
    saved = snapshot_logging_state()
    logging.disable(logging.CRITICAL)

    restore_logging_state(saved)

    assert logging.root.manager.disable == saved.disable_level


def test_a_handler_that_pytest_adds_after_the_snapshot_is_kept():
    """pytest adds a new capture handler for each phase of a test, also after the fixture saved the state."""
    from _pytest.logging import LogCaptureHandler

    saved = snapshot_logging_state()
    handler = LogCaptureHandler()
    logging.root.addHandler(handler)
    try:
        restore_logging_state(saved)

        assert handler in logging.root.handlers
    finally:
        logging.root.removeHandler(handler)


def test_the_stream_handler_of_setup_logging_does_not_reach_a_later_log_line(tmp_path, monkeypatch, capsys):
    """A run of setup_logging() on a stream that is then closed leaves no logging error behind."""
    monkeypatch.chdir(tmp_path)
    saved = snapshot_logging_state()
    stream = io.StringIO()
    setup_logging(log_level="INFO", stream=stream)
    stream.close()

    restore_logging_state(saved)
    logging.getLogger("test_logging_isolation.later").warning("a later line")

    assert "Logging error" not in capsys.readouterr().err
