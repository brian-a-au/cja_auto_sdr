"""What the tool asks Adobe for: every field that it reads, and nothing that it does not need.

The fake API of the harness sends hidden components and most fields only on request, as the real one does.
Each test compares two runs of the same command, so it needs no list of right answers, and a new mode is
covered by its entry in ``MODES``.
"""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

import pytest

from tests.contract_harness import (
    DV_ID,
    MODES,
    CliResult,
    FakeAdobe,
    FakeOrg,
    Mode,
    Workspace,
    component,
    healthy_org,
    run_cli,
    with_slashes,
)
from tests.contract_run_oracles import report_files

ONLINE = [mode for mode in MODES if mode.network and not mode.subprocess_only]
VOLATILE = re.compile(
    r"\d{4}-\d\d-\d\d[T ][\d:.,+Z-]+(?: [A-Z]{2,4})?|\b\d+\.\d+ ?s(?:econds)?\b(?:\s*\(\s*[\d.]+%\))?|_seconds\": [\d.]+|Throughput: [\d.]+|\b[0-9a-f]{8,64}\b|\d{8}_\d{6}"
)


def _seen(result: CliResult, root: Path) -> dict[str, str]:
    """Everything that a run shows or writes, without times and without the name of its folder."""
    texts = {"exit code": str(result.exit_code), "standard output": result.stdout, "standard error": result.stderr}
    for name in report_files(result):
        if result.written[name].suffix != ".xlsx":  # The JSON form of the same command has the same data.
            texts[name] = result.written[name].read_text(encoding="utf-8")
    return {
        VOLATILE.sub("#", name): VOLATILE.sub("#", with_slashes(text).replace(root.as_posix(), ""))
        for name, text in texts.items()
    }


def _differences(mode: Mode, one: FakeOrg, other: FakeOrg, tmp_path: Path) -> list[str]:
    """Lines that are different when the same command reads the one organization and the other."""
    found = []
    for options in ((), ("--format", "json")):
        if options and "--format" in mode.argv:
            continue
        texts = []
        for name, org in (("one", one), ("other", other)):
            folder = tmp_path / f"{mode.name} {len(options)} {name}"
            texts.append(_seen(run_cli((*mode.argv, *options), Workspace.create(folder), org=org), folder))
        for place in texts[0].keys() | texts[1].keys():
            first, second = (text.get(place, "").splitlines() for text in texts)
            if "--batch" in mode.argv:
                # The harness uses threads for the worker processes. They share one log, and a record can get lost.
                first, second = ([line for line in lines if " - INFO - " not in line] for lines in (first, second))
            changed = [line for line in second if line not in first] or [line for line in first if line not in second]
            if first != second and changed:
                found.append(f"{' '.join((mode.name, *options))}, {place}: {changed[0].strip()[:160]}")
    return found


def test_every_field_that_is_read_is_requested(tmp_path):
    """The output is the same when the API sends everything and when it sends what was asked for."""
    generous = healthy_org()
    generous.sends_everything = True
    lost = [text for mode in ONLINE for text in _differences(mode, healthy_org(), generous, tmp_path)]
    assert not lost, (
        "Adobe sends most fields only when the request names them in 'expansion' (cjapy: full=True), and this output "
        "changes when it sends them all. A mock that always sends a field hides that. Request the field:\n"
        + "\n".join(lost)
    )


SHOWS_HIDDEN = dict.fromkeys(
    ("dry_run", "stats", "describe_dataview", "list_metrics", "list_dimensions"),
    "The inspection commands count hidden components too (tests/test_discovery_component_consistency.py).",
)
"""Modes that show hidden components -> the reason. All other modes leave them out."""


def test_every_mode_treats_a_hidden_component_the_same_way(tmp_path):
    """Two commands that count the components of one data view must agree."""
    org = healthy_org()
    org.metrics[DV_ID].append(component("metrics", "concealed", "Concealed", hidden=True))
    org.dimensions[DV_ID].append(component("dimensions", "concealed", "Concealed", hidden=True))
    shown = {mode.name: _differences(mode, healthy_org(), org, tmp_path) for mode in ONLINE}
    shown = {name: texts for name, texts in shown.items() if texts}
    new = [text for name in shown.keys() - SHOWS_HIDDEN.keys() for text in shown[name]]
    assert not new, (
        "These commands show or count a hidden component. The other reports leave it out, so the numbers disagree. "
        "Fetch the components without inclType='hidden':\n" + "\n".join(new)
    )
    assert not (left := SHOWS_HIDDEN.keys() - shown.keys()), (
        f"These commands of SHOWS_HIDDEN do not count a hidden component any more: {sorted(left)}. The inspection "
        "commands must agree with each other, so fetch with the shared _ComponentFetchSpec (inclType='hidden'), or "
        "change all of them together."
    )


LISTS_ALL = {
    "dry_run": "The dry run also tests the connection, and it does so with the listing.",
}
"""Modes that name their data views and still ask for the list of all of them -> the reason."""


def test_a_command_asks_only_for_what_it_needs(tmp_path):
    """No request is made twice, and the ID of a data view is enough to read it.

    An organization can have thousands of data views. A command that lists all of them to find the name of one
    is slow there, and in a test with two data views nobody sees it.
    """
    problems, listing = [], set()
    for mode in ONLINE:
        result = run_cli(mode.argv, Workspace.create(tmp_path / mode.name))
        paths = [path for _, path in result.requests if "/ims/" not in path]
        problems += [
            f"{mode.name} asks {number} times for {path}"
            for path, number in Counter(paths).items()
            if number > (2 if "--batch" in mode.argv and "/dataviews/" not in path else 1)
        ]
        if DV_ID in mode.argv and any(path.endswith("/data/dataviews") for path in paths):
            listing.add(mode.name)
    problems += [f"{name} lists all data views, although it was given an ID" for name in listing - LISTS_ALL.keys()]
    assert not problems, (
        "Each request costs seconds. Keep the first answer and pass it on, and read one data view with "
        "getDataView(id):\n" + "\n".join(problems)
    )
    assert not LISTS_ALL.keys() - listing, f"Remove these from LISTS_ALL: {LISTS_ALL.keys() - listing}"


@pytest.mark.parametrize("path", ["/data/dataviews/dv_contract_one/metrics", "/data/connections"])
def test_the_fake_api_sends_a_field_only_on_request(path):
    fake = FakeAdobe(healthy_org())
    url = f"https://cja.adobe.io{path}"
    field = "ownerFullName" if path.endswith("connections") else "sourceFieldType"
    assert field not in fake.request("GET", url).json()["content"][0]
    assert field in fake.request("GET", url, {"expansion": f"type,{field}"}).json()["content"][0]
