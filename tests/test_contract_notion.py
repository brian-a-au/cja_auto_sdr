"""A publish to Notion that stops half way is repaired by the next one.

``FakeNotion`` keeps its pages between the runs and refuses one request of the first run. The run
after it must leave the same workspace as a run with no failure: one page, one row, whole content.
"""

from __future__ import annotations

import copy
import re
from collections import defaultdict

import pytest

from cja_auto_sdr.output.notion_database import DATABASE_SCHEMA
from tests.contract_harness import CliResult, Workspace, run_cli
from tests.contract_notion import NOTION_ENV, FakeNotion

PAGE_SIZE = 3
"""Small, so that the blocks of one page need several requests."""


def _publish(workspace: Workspace, notion: FakeNotion, *options: str) -> CliResult:
    argv = ["--push-to-notion", "{sdr_json}", "--notion-database-id", "database-0", *options]
    return run_cli(argv, workspace, env=NOTION_ENV, patches=[notion.patcher])


def _empty_notion() -> FakeNotion:
    """A workspace with an empty registry database."""
    notion = FakeNotion(page_size=PAGE_SIZE)
    properties = {name: {"type": next(iter(entry)), **entry} for name, entry in DATABASE_SCHEMA.items()}
    source = {"id": "source-0", "properties": properties}
    notion.databases["database-0"] = {"object": "database", "id": "database-0", "data_sources": [source]}
    return notion


def _content(notion: FakeNotion) -> tuple[int, int, list[str]]:
    """The number of detail pages and rows, and every text, without the time of the publish."""
    rows = len(notion.rows())
    cells = [re.sub(r"\d{4}-\d\d-\d\d[T ][\d:.+Z-]*|page-\d+", "*", cell) for cell in notion.cells()]
    return len(notion.pages) - rows, rows, sorted(cells)


def _positions(requests: list[str]) -> dict[int, str]:
    """The first, the second and the last request of each kind. A page has too many blocks to try them all."""
    kinds: dict[str, list[int]] = defaultdict(list)
    for number, request in enumerate(requests):
        kinds[re.sub(r"(page|block|source|database)-\d+", "*", request)].append(number)
    return {
        number: kind for kind, found in kinds.items() for number in {found[0], found[min(1, len(found) - 1)], found[-1]}
    }


@pytest.mark.parametrize("start", ["first publish", "update"])
def test_a_publish_that_stops_is_repaired_by_the_next_one(start, tmp_path):
    workspace = Workspace.create(tmp_path)
    workspace.make_sdr_json()
    registry = workspace.root / ".notion_pages.json"
    clean = _empty_notion()
    assert _publish(workspace, clean).exit_code == 0
    wanted = _content(clean)
    assert wanted[:2] == (1, 1), "One publish must make one page and one row."
    stored = registry.read_bytes()
    before = copy.deepcopy((clean.children, clean.pages, clean._counter))

    def fresh() -> FakeNotion:
        """The workspace and the registry file as they are before the publish."""
        notion = _empty_notion()
        registry.unlink(missing_ok=True)
        if start == "update":
            notion.children, notion.pages, notion._counter = copy.deepcopy(before)
            registry.write_bytes(stored)
        return notion

    good = fresh()
    result = _publish(workspace, good)
    assert result.exit_code == 0, result.describe()
    problems = [] if _content(good) == wanted else ["with no failure: the content differs from the first publish"]
    for position, kind in _positions(good.requests).items():
        notion = fresh()
        notion.fail_at = position
        stopped = _publish(workspace, notion)
        where = f"request {position} ({kind}) was refused"
        if stopped.exit_code == 0 or stopped.escaped is not None:
            problems.append(f"{where}: exit code {stopped.exit_code}, {stopped.escaped!r}")
        notion.fail_at = -1
        again = _publish(workspace, notion)
        pages, rows, cells = _content(notion)
        if again.exit_code or (pages, rows) != wanted[:2]:
            problems.append(f"{where}: exit code {again.exit_code}, {pages} pages and {rows} rows after the next run")
        elif cells != wanted[2]:
            problems.append(f"{where}: the page has {len(cells)} texts after the next run, and not {len(wanted[2])}")
    assert not problems, (
        "Store the ID of a page as soon as it exists, list all blocks before the first one is deleted, and let the "
        "next run start again:\n" + "\n".join(problems)
    )
