"""Rules about streams, exit codes and failures that hold for every command of the CLI.

Each function takes a ``CliResult`` of ``contract_harness`` and returns the broken rules as
text. An empty list means that the run is fine. The functions look only at what a user can
see, so they need no change for a new mode, format or writer.
"""

from __future__ import annotations

import csv
import functools
import io
import json
import re
from argparse import Namespace
from collections import Counter
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, replace
from typing import Any

from tests.contract_harness import CliResult, with_slashes

STDOUT_NAMES = ("-", "stdout")
TEXT_LOG_RECORD = re.compile(r"^(?:\d{4}-\d\d-\d\d[ T]\d\d:\d\d:\d\d\S* - )?(?:DEBUG|INFO|WARNING|ERROR|CRITICAL) - ")
FAILURE_WORDS = re.compile(
    r"fail|error|unavailable|incomplete|could not|cannot|not found|\bn/a\b|denied|unauthori[sz]ed|partial|no longer|already exists",
    re.IGNORECASE,
)
INTERPRETER_MESSAGE = re.compile(
    r"not supported between instances of|object has no attribute|object is not (?:subscriptable|iterable|callable)"
    r"|unexpected keyword argument|(?:list|string) indices must be|object of type '\w+' has no len"
    r"|If using all scalar values|must be of the same length|truth value of a \w+ is ambiguous"
)
"""What Python and pandas say about a bug in the code. A broad ``except`` can print it as if a request had failed."""
PROGRESS_LINE = re.compile(r"\W*[A-Z][a-z]+ing\b.*\.\.\.\s*$")
"""A line like ``Connecting to CJA API...``."""
SUCCESS_CLAIM = re.compile(
    r"^\W*(?:SUCCESS\b(?! rate)|.*\ball validations passed\b|.*\b(?:generated|created|saved|completed|imported) successfully\b)",
    re.IGNORECASE | re.MULTILINE,
)
TRACEBACK = "Traceback (most recent call last)"


@functools.cache  # The real parser needs 5 ms, and several rules ask for the same command line.
def parsed(argv: tuple[str, ...]) -> Namespace:
    """What the command line asks for, as the real parser reads it."""
    from cja_auto_sdr.cli.parser import parse_arguments

    return parse_arguments(list(argv), enable_autocomplete=False)


def json_document(text: str) -> Any | None:
    try:
        return json.loads(text)
    except ValueError:
        return None


def wants_json_errors(args: Namespace) -> bool:
    return bool(
        args.agent_mode or args.log_format == "json" or args.format in ("json", "csv") or args.output in STDOUT_NAMES
    )


def machine_stdout(args: Namespace) -> str | None:
    """The format of the document that the caller will parse from stdout, or None."""
    if args.run_summary_json in STDOUT_NAMES:
        return "json"
    if args.output in STDOUT_NAMES and args.format in ("json", "csv"):
        return args.format
    return None


# ---------------------------------------------------------------------------
# Streams
# ---------------------------------------------------------------------------


def _terminal_problems(result: CliResult) -> Iterator[str]:
    for name, text in (("stdout", result.stdout), ("stderr", result.stderr)):
        if "\r" in text.replace("\r\n", "\n"):
            yield f"{name} has a carriage return (a progress bar), but it is not a terminal"
        if "\x1b" in text:
            yield f"{name} has a terminal escape code, but it is not a terminal"


def _csv_problem(text: str) -> str | None:
    rows = list(csv.reader(io.StringIO(text)))
    if not rows or len(rows[0]) < 1 or {len(row) for row in rows} != {len(rows[0])}:
        return "stdout is not one CSV table"
    return None


def stream_problems(result: CliResult) -> list[str]:
    """The rules about what may be on stdout and on stderr."""
    args = parsed(result.argv)
    problems = list(_terminal_problems(result))
    document = machine_stdout(args)
    out_lines, err_lines = result.stdout.splitlines(), result.stderr.splitlines()

    if document or args.quiet or args.agent_mode:
        if records := [line for line in out_lines if TEXT_LOG_RECORD.match(line) or line.startswith('{"timestamp"')]:
            problems.append(f"stdout has a log record: {records[0]!r}")
    if document and result.stdout.strip():
        if document == "json" and json_document(result.stdout) is None:
            problems.append("stdout is not one JSON document")
        if document == "csv" and json_document(result.stdout) is None and (problem := _csv_problem(result.stdout)):
            problems.append(problem)
        if document == "csv" and json_document(result.stdout) is not None and "csv" not in result.stderr.lower():
            problems.append("--format csv gives JSON, and no message says so")
    to_stdout = document or args.output in STDOUT_NAMES
    if to_stdout and result.exit_code in (0, 2, 3) and not result.stdout.strip() and not report_files(result):
        problems.append("the run succeeded, but the document is neither on stdout nor in a file")

    problems += misplaced_error_problems(result)
    if args.log_format == "json" and (
        records := [line for line in out_lines + err_lines if TEXT_LOG_RECORD.match(line)]
    ):
        problems.append(f"--log-format json, but a log record is plain text: {records[0]!r}")
    if args.quiet and result.exit_code == 0:
        noise = [
            line for line in err_lines if line.strip() and not re.match(r"\W*(warning|notice)", line, re.IGNORECASE)
        ]
        if noise and args.run_summary_json not in STDOUT_NAMES:
            problems.append(f"--quiet, but stderr has: {noise[0]!r}")
        if report_files(result) and result.stdout.strip():
            problems.append(f"--quiet and the result is in a file, but stdout has: {out_lines[0]!r}")
        progress = [line for line in out_lines if PROGRESS_LINE.match(line)]
        if progress:
            problems.append(f"--quiet, but stdout has a progress line: {progress[0]!r}")
    if len(repeated := echoed_messages(result)) > 2:
        problems.append(f"{len(repeated)} messages are both a log record and a printed line, e.g. {repeated[0]!r}")
    if json_document(result.stdout) is None and (blocks := repeated_blocks(result)):
        problems.append(f"the run prints the same block of text twice, from the line {blocks[0]!r}")
    return problems


def lost_result_problems(result: CliResult) -> list[str]:
    """After a run that succeeded, the document is on stdout, or a message or the user names the file or folder that has it."""
    if result.exit_code not in (0, 2, 3):
        return []
    output_format = parsed(result.argv).format
    if output_format in ("json", "csv") and json_document(result.stdout) is not None:
        return []
    if output_format == "csv" and result.stdout.strip() and _csv_problem(result.stdout) is None:
        return []
    files = report_files(result)
    said = with_slashes("\n".join((*result.argv, result.stdout, result.stderr)))
    if any(name in said or name.split("/")[0] in said for name in files):
        return []
    if files:
        return [f"the result is in {files[0]}, and no message says so"]
    return [] if result.stdout.strip() else ["the result is neither on stdout nor in a file"]


def misplaced_error_problems(result: CliResult) -> list[str]:
    """An error message is on stderr, so it is still seen when stdout goes to a file or to a program."""
    if result.exit_code == 1 and FAILURE_WORDS.search(result.stdout) and not FAILURE_WORDS.search(result.stderr):
        return ["exit 1, but the error message is on stdout and not on stderr"]
    return []


def echoed_messages(result: CliResult) -> list[str]:
    """Messages that a user reads twice, because the code both logs and prints them."""
    logged, printed = set(), set()
    for line in (result.stdout + "\n" + result.stderr).splitlines():
        record = TEXT_LOG_RECORD.match(line)
        text = re.sub(r"^\[[\w-]+\]\s*", "", (line[record.end() :] if record else line).strip())
        if len(text) > 20 and re.search(r"[a-zA-Z]{3}", text):
            (logged if record else printed).add(text)
    return sorted(logged & printed)


BLOCK_LINES = 5


def repeated_blocks(result: CliResult) -> list[str]:
    """The first text line of each block that the run prints twice, such as a summary table with its rulers.

    Log records do not count: two workers that log the same steps in the same millisecond are no repetition. The
    further lines of a record do count, because a summary that is logged and printed is one.
    """
    lines = [
        line.strip()
        for line in (result.stdout + "\n" + result.stderr).splitlines()
        if line.strip() and not TEXT_LOG_RECORD.match(line) and not line.startswith('{"timestamp"')
    ]
    seen: set[tuple[str, ...]] = set()
    repeated = []
    for start in range(len(lines) - BLOCK_LINES + 1):
        block = tuple(lines[start : start + BLOCK_LINES])
        texts = [line for line in block if re.search(r"\w", line)]
        if len(set(texts)) >= 3 and block in seen:
            repeated.append(texts[0])
        seen.add(block)
    return repeated


def report_files(result: CliResult) -> list[str]:
    """The files that the run wrote, without its log."""
    return [name for name in result.written if not name.startswith("logs")]


# ---------------------------------------------------------------------------
# Failures
# ---------------------------------------------------------------------------


def traceback_problems(result: CliResult) -> list[str]:
    """No exception may leave ``main()``, and none may be printed.

    The record of a logger can hold a traceback on purpose (``logger.exception``), so a
    traceback after a log record of the level ERROR is allowed.
    """
    if result.escaped is not None:
        return [f"{type(result.escaped).__name__} left main(): {result.escaped}"]
    for text in (result.stdout, result.stderr):
        # A JSON log record holds the traceback as text in one line. That is fine.
        plain = "\n".join(line for line in text.splitlines() if not line.startswith("{"))
        before, found, _ = plain.partition(TRACEBACK)
        records = [line for line in before.splitlines() if TEXT_LOG_RECORD.match(line)]
        if found and not any(re.search(r"(ERROR|CRITICAL) - ", record) for record in records):
            return ["a Python traceback is on the terminal"]
        messages = "\n".join(line for line in _messages(text) if not re.match(r"\w+Error: ", line))
        if found := INTERPRETER_MESSAGE.search(messages):
            return [f"a message for the user is an error text of Python itself: {found[0]!r}"]
    return bare_key_problems(result)


def _messages(text: str) -> Iterator[str]:
    """The lines of a stream. Of a JSON log record it is only the message, without the traceback next to it."""
    for line in text.splitlines():
        record = json_document(line) if line.startswith('{"timestamp"') else None
        yield str(record["message"]) if isinstance(record, dict) and "message" in record else line


def bare_key_problems(result: CliResult) -> list[str]:
    """No message ends in a quoted key only, as ``Failed to list data views: 'content'`` does."""
    texts = [f"error: {entry['error']}" for entry in json_errors(result)]
    texts += _messages(result.stdout + "\n" + result.stderr)
    for text in texts:
        # An OSError ends in a quoted path, so a text with a slash is not the text of a KeyError.
        # A line that starts with KeyError is the last line of the traceback of a log record.
        failed = r"(?!\w+Error: )[^{}]*(?:ERROR|[Ee]rror|[Ff]ailed|[Cc]ould not)\b[^{}]*(?:: |\()"
        bare = re.fullmatch(failed + r"['\"]([^'\"/\\]+)['\"][).]*", text.strip())
        if bare and not any(bare[1] in argument or argument in bare[1] for argument in result.argv):
            return [f"str() of a KeyError is only the key, and it says nothing to the user: {text!r}"]
    return []


def json_errors(result: CliResult) -> list[dict[str, Any]]:
    """The error lines ``{"error": ..., "error_type": ...}`` on stderr."""
    found = (json_document(line) for line in result.stderr.splitlines())
    return [entry for entry in found if isinstance(entry, dict) and entry.get("error") and entry.get("error_type")]


def error_report_problems(result: CliResult, *, json_expected: bool) -> list[str]:
    """A run that exits 1 says why, claims no success, and uses JSON when the caller asked for it."""
    if result.exit_code != 1:
        return []
    problems = []
    document = json_document(result.stdout)
    if isinstance(document, dict) and document.get("ok") is False:
        return []  # The document on stdout is the failure report, as in the credentials standard.
    # The records of a log report the steps, so their "successfully" is not about the run.
    lines = (result.stdout + "\n" + result.stderr).splitlines()
    console = "\n".join(line for line in lines if not TEXT_LOG_RECORD.match(line))
    if not FAILURE_WORDS.search(console) and not re.search(r"\binvalid\b|\bno \w+", console, re.IGNORECASE):
        problems.append("exit 1, but neither stdout nor stderr has an error message")
    if claim := SUCCESS_CLAIM.search(console):
        problems.append(f"exit 1, but the output claims success: {claim[0].strip()!r}")
    if doubled := re.search(r"(\b\w[^:\n]{7,}: )\1", console):
        problems.append(f"the error message repeats its prefix: {doubled[0]!r}")
    wants_json = wants_json_errors(parsed(result.argv))
    if not wants_json and (lines := json_errors(result)):
        problems.append(f"nobody asked for JSON, but this error line is JSON: {lines[0]!r}")
    if json_expected and wants_json:
        if not json_errors(result):
            problems.append('exit 1 with machine output, but stderr has no line {"error": ..., "error_type": ...}')
        plain = [line for line in result.stderr.splitlines() if re.match(r"\W*(ERROR|FAILED)\b(?! - )", line)]
        if plain:
            problems.append(f"exit 1 with machine output, but this error line is not JSON: {plain[0]!r}")
    return problems


def readable_text(result: CliResult) -> str:
    """Everything that a user reads after the run: both streams and the text reports."""
    parts = [result.stdout, result.stderr]
    for name in report_files(result):
        if result.written[name].suffix in (".json", ".csv", ".md", ".html"):
            parts.append(result.written[name].read_text(encoding="utf-8", errors="replace"))
    return "\n".join(parts)


def _numbers(value: Any, path: str = "", *, failed: bool = False) -> Iterator[tuple[str, float]]:
    """The numbers of a JSON document with their paths, without those of an object that says it failed."""
    if isinstance(value, dict):
        own_text = " ".join(str(item) for item in value.values() if isinstance(item, str))
        failed = failed or bool(value.get("error")) or bool(FAILURE_WORDS.search(own_text))
        for key, item in value.items():
            yield from _numbers(item, f"{path}.{key}", failed=failed)
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from _numbers(item, f"{path}[{index}]", failed=failed)
    elif isinstance(value, (int, float)) and not isinstance(value, bool) and not failed:
        yield path, value


def zero_problems(result: CliResult, healthy: CliResult, kind: str) -> list[str]:
    """A part that could not be read must not be shown as zero.

    *kind* is the word for the part, for example ``metrics``. Compared with the healthy run,
    no number about that part may become 0, in a JSON document or in a text line.
    """
    faulted, expected = json_document(result.stdout), json_document(healthy.stdout)
    if faulted is not None and expected is not None:
        before = dict(_numbers(expected))
        lost = [
            path
            for path, value in _numbers(faulted)
            if value == 0 and before.get(path) and kind in path.replace("_", "").casefold()
        ]
        return [f"{kind} could not be read, but the document has 0 at {lost[0]}"] if lost else []
    pattern = re.compile(rf"(?<![\d.])0 {kind}\b|\b{kind}[^\n\w]*[:=]\s*0(?![\d.%])", re.IGNORECASE)
    new = Counter(pattern.findall(result.stdout)) - Counter(pattern.findall(healthy.stdout))
    return [f"{kind} could not be read, but the output says {next(iter(new)).strip()!r}"] if new else []


def _failure_lines(result: CliResult) -> set[str]:
    """The lines with a failure word, without the times in them."""
    lines = (re.sub(r"\d+(?:[.:]\d+)+\S*", "", line).strip() for line in readable_text(result).splitlines())
    return {line for line in lines if FAILURE_WORDS.search(line)}


def hidden_failure_problems(result: CliResult, healthy: CliResult) -> list[str]:
    """A run in which a request failed exits 1, or its output says that something is missing."""
    if result.exit_code == 1:
        return []
    if json_document(healthy.stdout) is not None:
        # A program reads only the document, so a warning on stderr is not enough.
        in_document = (replace(run, stderr="") for run in (result, healthy))
        if not set.difference(*map(_failure_lines, in_document)):
            return [f"a request failed, but the run exits {result.exit_code} and the JSON document does not say so"]
    if _failure_lines(result) - _failure_lines(healthy):
        return []
    return [f"a request failed, but the run exits {result.exit_code} and nothing says that a part is missing"]


def lost_neighbour_problems(result: CliResult, healthy: CliResult, neighbours: Iterable[str]) -> list[str]:
    """When a request for one data view fails, the results of the others stay in the output."""
    seen, expected = readable_text(result), readable_text(healthy)
    return [
        f"{name} did not fail, but the output has lost it"
        for name in neighbours
        if name in expected and name not in seen
    ]


def report(problems: dict[str, list[str]], rule: str) -> str:
    """One assertion message for the broken rules of many runs."""
    lines = [f"  {name}: {problem}" for name, found in problems.items() for problem in found]
    return "\n".join([f"{len(lines)} broken rule(s).", *lines[:25], rule])


# ---------------------------------------------------------------------------
# Accepted exceptions
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Accepted:
    """A broken rule that is accepted. ``case`` and ``problem`` are regular expressions."""

    mode: str
    case: str
    problem: str
    reason: str


def settle(mode: str, problems: dict[str, list[str]], accepted: Iterable[Accepted], rule: str) -> None:
    """Fail for every broken rule that is not accepted, and for every accepted entry that is not needed."""
    entries = [entry for entry in accepted if entry.mode == mode]
    used: set[Accepted] = set()
    left: dict[str, list[str]] = {}
    for case, found in problems.items():
        for problem in found:
            hits = [e for e in entries if re.fullmatch(e.case, case) and re.search(e.problem, problem)]
            used.update(hits)
            if not hits:
                left.setdefault(f"{mode} / {case}", []).append(problem)
    assert not left, report(left, rule)
    stale = [entry for entry in entries if entry not in used]
    assert not stale, f"These accepted exceptions are no longer needed. Delete them: {stale}"
