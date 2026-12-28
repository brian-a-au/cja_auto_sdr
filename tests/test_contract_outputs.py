"""Every mode in every format must write output that is valid and holds no leaked missing value.

The tests run the real CLI (see ``contract_harness.py``) with a normal, a hostile and an
empty organization, and judge each file and stream with ``contract_oracles.py``. The modes
come from ``MODES`` and the formats from the parser, so a new one is covered with no edit.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Iterator
from pathlib import Path

import pytest

from tests.contract_harness import (
    DV_ID,
    DV_ID_2,
    HOSTILE_TEXTS,
    MODES,
    CliResult,
    FakeOrg,
    Mode,
    Workspace,
    component,
    data_view,
    empty_org,
    healthy_org,
    hostile_org,
    mode_ids,
    run_cli,
)
from tests.contract_notion import NOTION_ENV, FakeNotion
from tests.contract_oracles import (
    Document,
    crash_problems,
    is_log,
    output_formats,
    read_text,
    single_formats,
    stream_document,
    text_problems,
    written_documents,
)

IN_PROCESS = [mode for mode in MODES if not mode.subprocess_only]
DATA_MODES = [mode for mode in IN_PROCESS if mode.network or any("{" in argument for argument in mode.argv)]

COMPOUND = 'x<i>=|\\|"\',`&lt;[a](b)\n\u540d'
"""One name with most of the characters that have a meaning in one of the formats."""

TEXT_ONLY = {
    ("dry_run", "json"): "The dry run is a check for people. It has no machine format.",
    ("dry_run", "csv"): "The dry run is a check for people. It has no machine format.",
    ("inventory_summary", "csv"): "The CLI warns that the inventory summary is console or JSON only.",
    ("org_stats", "csv"): "The CLI warns that the statistics are console or JSON only.",
    ("validate_config", "json"): "The check prints progress lines for people.",
    ("validate_config", "csv"): "The check prints progress lines for people.",
    ("profile_test", "csv"): "Profile commands know the formats console and JSON only.",
    ("notion_prune_orphans", "json"): "The command logs what it does and has no result data.",
    ("notion_prune_orphans", "csv"): "The command logs what it does and has no result data.",
    ("notion_repair_database", "json"): "The command logs what it does and has no result data.",
    ("notion_repair_database", "csv"): "The command logs what it does and has no result data.",
    ("push_to_notion", "json"): "The result is the Notion page. The command prints one status line.",
    ("push_to_notion", "csv"): "The result is the Notion page. The command prints one status line.",
}
"""Pairs of mode and format that print text for people although the format is a machine format."""

PLACEHOLDERS = re.compile(r"(?<![\w/])(N/A|Unknown|unknown)(?![\w/])")
KNOWN_PLACEHOLDERS = {
    ("batch", r"^N/A$|No data quality issues detected"): "The row that says that there is no quality issue has no item.",
    ("list_metrics", r"^N/A$"): "The API sends no owner for a metric, and the list shows N/A for it.",
    ("list_dimensions", r"^N/A$"): "The API sends no owner for a dimension, and the list shows N/A for it.",
}
"""Mode and pattern of a cell that may say "unknown" for a data view with complete data -> the reason."""


def _hostile() -> FakeOrg:
    """The hostile organization, with hostile names on the two data views that the modes read.

    The word "nan" is a legal name. It is left out here, because the search for leaked
    values cannot tell it from a leak. ``test_the_word_nan_is_a_name`` covers it.
    """
    org = hostile_org()
    for rows in (org.data_views, org.calculated_metrics, org.segments, *org.metrics.values(), *org.dimensions.values()):
        rows[:] = [row for row in rows if "nan_word" not in row["id"]]
    first, second = org.data_views[0], org.data_views[1]
    first.update(name=COMPOUND, description=COMPOUND, owner={"name": COMPOUND})
    second.update(name=None, description=None, owner=None)
    return org


def _run(mode: Mode, output_format: str, workspace: Workspace, org: FakeOrg) -> tuple[CliResult, list[Document]]:
    """Run one mode in one format and return every document that a user gets."""
    argv = [*mode.argv]
    if "--format" not in argv:
        argv += ["--format", output_format]
    argv += ["--output-dir", f"{output_format}_{len(list(workspace.root.iterdir()))}"]
    if mode.run_mode == "sdr" and "--batch" in argv:
        argv[1:3] = [row["id"] for row in org.data_views if "name" in row]  # Without a name key it is an API error.
    notion = FakeNotion()
    step_summary = workspace.root / "step_summary.md"
    step_summary.unlink(missing_ok=True)
    env = {**NOTION_ENV, "GITHUB_STEP_SUMMARY": str(step_summary)}
    result = run_cli(argv, workspace, org=org, env=env, patches=[notion.patcher])
    documents = written_documents(result)
    documents.append(Document("the Notion page", notion.cells(), [f"was refused: {text}" for text in notion.refused]))
    if (stream := stream_document(result, output_format)) and result.exit_code in (0, 2):
        documents.append(stream)
    else:
        documents.append(read_text("standard output", result.stdout))
    return result, documents


def _problems(
    mode: Mode, output_format: str, result: CliResult, documents: list[Document], unused: set
) -> Iterator[str]:
    yield from crash_problems(result)
    for document in documents:
        if document.name == "standard output" and document.problems and (mode.name, output_format) in TEXT_ONLY:
            unused.discard((mode.name, output_format))
            document.problems.clear()
        for problem in [*document.problems, *text_problems(document)]:
            yield f"{document.name} {problem}"


def _shape(result: CliResult) -> tuple:
    """What a run wrote, without times. Formats with the same shape take the same way through the code."""
    text = re.sub(r"\d[\d:.T+-]*", "0", result.stdout)
    return text, tuple(sorted(Path(name).suffix for name in result.written if not is_log(name)))


@pytest.mark.parametrize("mode", DATA_MODES, ids=mode_ids(DATA_MODES))
def test_output_is_valid_for_every_format_and_organization(mode, tmp_path):
    """No format may break, and no missing value may show as text, whatever the names in the data are.

    All three organizations must be accepted in the same formats. A name with a pipe
    character or without a value is legal in CJA, so it must not make a command fail.
    """
    workspace = Workspace.create(tmp_path)
    problems, shapes = [], []
    unused = {key for key in (*KNOWN_PLACEHOLDERS, *TEXT_ONLY) if key[0] == mode.name}

    def known(cell: str) -> bool:
        used = {key for key in KNOWN_PLACEHOLDERS if key[0] == mode.name and re.search(key[1], cell)}
        unused.difference_update(used)
        return bool(used)

    distinct = single_formats()
    for output_format in output_formats():
        result, documents = _run(mode, output_format, workspace, healthy_org())
        found = list(_problems(mode, output_format, result, documents, unused))
        found += [
            f"{document.name} says {match[0]!r} for complete data: {cell[:120]!r}"
            for document in documents
            for cell in document.cells
            if (match := PLACEHOLDERS.search(cell)) and not known(cell)
        ]
        organizations = {"hostile": _hostile(), "empty": empty_org()}
        if output_format not in distinct or (_shape(result) in shapes):
            organizations = {}  # A shorthand, or a format that this mode treats like an earlier one.
        shapes.append(_shape(result))
        for name, org in organizations.items():
            other, documents = _run(mode, output_format, workspace, org)
            found += [f"({name} organization) {text}" for text in _problems(mode, output_format, other, documents, unused)]
            if name == "hostile" and (result.exit_code == 1) != (other.exit_code == 1):
                found.append(f"exit {other.exit_code} with the hostile organization: {other.stderr[-500:]}")
            if other.exit_code == 1 and not other.stderr.strip():
                found.append(f"({name} organization) exit 1 without a message")
        problems += [f"[{output_format}] {problem}" for problem in dict.fromkeys(found)]
    assert not unused, f"Nothing needs these entries of KNOWN_PLACEHOLDERS or TEXT_ONLY. Remove them: {unused}"
    assert not problems, (
        f"{len(problems)} problems in the output of {mode.name!r}. Escape or blank the value in the writer, "
        "with the shared helper of that format:\n" + "\n".join(problems[:25])
    )
