"""Every table that the CLI prints must keep its columns apart and its values whole.

The tests run each mode of the CLI with names that have no space in them. So a value that is
glued to its neighbour, or that lost some characters, is a word that the test does not know.
"""

from __future__ import annotations

import re

import pytest

from tests.contract_harness import (
    DV_ID,
    MODES,
    FakeOrg,
    Mode,
    Workspace,
    data_view,
    healthy_org,
    mode_ids,
    run_cli,
    with_slashes,
)
from tests.contract_notion import NOTION_ENV, FakeNotion
from tests.contract_oracles import printed_text, table_problems, word_problems

NO_TABLE = {
    "completion": "It prints a program for the shell.",
    "notion_repair_database": "It needs a database that exists, and it writes log lines only.",
    "notion_prune_orphans": "It writes log lines only.",
}
"""Modes that print nothing in columns for people -> the reason."""

FULL_ORG_REPORT = Mode(
    "org_report_full",
    "org_report",
    (
        *("--org-report", "--include-names", "--include-metadata", "--include-drift", "--cluster"),
        *("--overlap-threshold", "0.2", "--audit-naming", "--owner-summary", "--flag-stale", "--trending-window", "5"),
    ),
)
"""The org report with each of its optional sections."""

CONSOLE_MODES = [mode for mode in (*MODES, FULL_ORG_REPORT) if not mode.subprocess_only and mode.name not in NO_TABLE]
SHORT, LONG = (0, 4), (3, 18, 60)
"""Lengths of the values. The long ones do not fit into any column, so they push the next column to the side."""

HAS_CONSOLE_FORMAT = {"diff", "diff_snapshot", "compare_snapshots", "org_report", "stats", "discovery"}


class _Words:
    """Makes values without a space, and remembers them."""

    def __init__(self, sizes: tuple[int, ...]) -> None:
        self.sizes = sizes
        self.known: set[str] = set()

    def new(self, prefix: str = "") -> str:
        number = len(self.known)
        word = f"{prefix}Qz{number:03d}{'k' * self.sizes[number % len(self.sizes)]}Zz"
        self.known.add(word)
        return word


def _org_of_words(words: _Words, *, new_ids: bool) -> FakeOrg:
    """The normal organization with an unknown word as each name, owner, description and in some IDs."""
    org = healthy_org()
    for number in range(3):
        # The org report lists all data views, so it also needs IDs of each length.
        dv_id = words.new("dv_")
        org.data_views.append(data_view(dv_id, "", owner={"name": ""}))
        org.metrics[dv_id], org.dimensions[dv_id] = org.metrics[DV_ID][: number + 1], org.dimensions[DV_ID]
    text = org.to_json()
    replaced = {DV_ID: "dv_", "metrics/orders": "metrics/", "dimensions/page_type": "dimensions/"} if new_ids else {}
    for old, prefix in replaced.items():
        text = text.replace(f'"{old}"', f'"{words.new(prefix)}"')
    org = FakeOrg.from_json(text)
    tables = (org.data_views, org.calculated_metrics, org.segments, *org.metrics.values(), *org.dimensions.values())
    for row in (*(row for rows in tables for row in rows), *org.connections):
        row["name"] = words.new()
        for key in ("title", "description", "ownerFullName"):
            row[key] = words.new()
        row["owner"] = {"name": words.new()}
        for data_set in row.get("dataSets", ()):
            data_set["name"] = words.new()
    return org


def _stable(text: str) -> list[str]:
    """The lines without times and sizes. The lines of threads come in any order."""
    # The performance summary pads its times, and 9.9% has one space more than 10.1%.
    text = re.sub(r" +(\d+\.\d+s\b)|(?<=\() *(\d+\.\d+%)", lambda match: " " + (match[1] or match[2]), text)
    return sorted(re.sub(r"\d[\d:.T+-]*", "0", line).strip() for line in text.splitlines())


RUNS = {
    "plain": (SHORT, {}),
    "color": (SHORT, {"NO_COLOR": "", "FORCE_COLOR": "1"}),
    "narrow": (LONG, {"COLUMNS": "50"}),
}


@pytest.mark.parametrize("mode", CONSOLE_MODES, ids=mode_ids(CONSOLE_MODES))
def test_a_printed_table_keeps_its_columns_and_its_values(mode, tmp_path):
    """Colors change nothing but the color, and a narrow terminal glues or cuts nothing."""
    argv = list(mode.argv)
    if mode.run_mode in HAS_CONSOLE_FORMAT:
        argv += ["--format", "console"]
    if "--batch" in argv:
        argv += ["--workers", "1"]  # The harness uses threads for processes, and two of them share one log.
    new_ids = not any("{" in argument for argument in argv)  # A stored file has the normal IDs.
    seen_ids = {DV_ID}
    texts, problems = [], []
    for name, (sizes, env) in RUNS.items():
        words = _Words(sizes)
        org = _org_of_words(words, new_ids=new_ids)
        if new_ids:
            argv = [org.data_views[0]["id"] if argument in seen_ids else argument for argument in argv]
            seen_ids = {org.data_views[0]["id"]}
        workspace = Workspace.create(tmp_path / name)
        for _ in range(3 if "--trending-window" in argv else 1):  # A trend needs reports from before.
            result = run_cli(argv, workspace, org=org, env={**NOTION_ENV, **env}, patches=[FakeNotion().patcher])
        assert result.exit_code in (0, 2), result.describe()
        text = printed_text(result.stdout)
        texts.append(_stable(with_slashes(text).replace((tmp_path / name).as_posix(), "")))
        found = word_problems(text, words.known, int(env.get("COLUMNS", 120)))
        found += table_problems(text) if sizes == SHORT else []
        problems += [f"{name}: {problem}" for problem in found]
    assert not problems, (
        "Give each column at least one space after its longest value. Cut with cut_text() of core/text.py, "
        "which adds '...'.\n" + "\n".join(problems[:20])
    )
    assert texts[0] == texts[1], (
        "The color codes move the text. Pad the text before it gets its color, or use ANSIColors.rjust()."
    )
