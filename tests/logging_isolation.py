"""Save and restore the state of the logging module around each test.

``setup_logging()`` and some commands add a ``StreamHandler`` that keeps the
``sys.stdout`` or ``sys.stderr`` of the moment. Under ``capsys`` that stream is
closed when the test ends. A handler that stays on a logger after the test then
writes "--- Logging error ---" and "ValueError: I/O operation on closed file."
to stderr in a later test of the same process, and that test fails.
``tests/conftest.py`` uses these functions in an autouse fixture, so no test
can leave a handler, a level, a ``propagate`` flag or a ``disabled`` flag
behind for the next test.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass


@dataclass(frozen=True)
class LoggerState:
    """The parts of one logger that a test can change."""

    handlers: tuple[logging.Handler, ...]
    level: int
    propagate: bool
    disabled: bool


def _is_pytest_handler(handler: logging.Handler) -> bool:
    """Return True for a handler of pytest's own logging plugin.

    pytest adds and removes these itself around each phase of a test, so they
    are neither saved nor removed here.
    """
    return type(handler).__module__.startswith("_pytest")


def _all_loggers() -> dict[str | None, logging.Logger]:
    loggers: dict[str | None, logging.Logger] = {None: logging.root}
    for name, logger in list(logging.Logger.manager.loggerDict.items()):
        if isinstance(logger, logging.Logger):
            loggers[name] = logger
    return loggers


def _state_of(logger: logging.Logger) -> LoggerState:
    return LoggerState(
        handlers=tuple(handler for handler in logger.handlers if not _is_pytest_handler(handler)),
        level=logger.level,
        propagate=logger.propagate,
        disabled=logger.disabled,
    )


@dataclass(frozen=True)
class LoggingState:
    """The state of every logger, and the level given to ``logging.disable()``."""

    loggers: dict[str | None, LoggerState]
    disable_level: int


_NEW_LOGGER_STATE = LoggerState(handlers=(), level=logging.NOTSET, propagate=True, disabled=False)


def snapshot_logging_state() -> LoggingState:
    """Return the state of the root logger and of every named logger."""
    return LoggingState(
        loggers={name: _state_of(logger) for name, logger in _all_loggers().items()},
        disable_level=logging.root.manager.disable,
    )


def restore_logging_state(saved: LoggingState) -> None:
    """Put every logger back to the state in ``saved``.

    A handler that was added since the snapshot is removed and closed. A logger
    that did not exist at the snapshot gets the state of a new logger: no
    handlers, level NOTSET, ``propagate`` True and ``disabled`` False. The
    handlers of pytest's logging plugin are kept as they are.
    """
    kept = {id(handler) for state in saved.loggers.values() for handler in state.handlers}
    for name, logger in _all_loggers().items():
        state = saved.loggers.get(name, _NEW_LOGGER_STATE)
        for handler in list(logger.handlers):
            if _is_pytest_handler(handler) or handler in state.handlers:
                continue
            logger.removeHandler(handler)
            if id(handler) not in kept:
                handler.close()
        for handler in state.handlers:
            if handler not in logger.handlers:
                logger.addHandler(handler)
        # setLevel() clears the level cache of every logger, so call it only on a change.
        if logger.level != state.level:
            logger.setLevel(state.level)
        logger.propagate = state.propagate
        logger.disabled = state.disabled
    if logging.root.manager.disable != saved.disable_level:
        logging.disable(saved.disable_level)
