"""A batch accounts for every data view, and it leaves no process behind.

The first test runs the workers as threads and lets them end in a random order. The second one uses
real worker processes, which see only what is sent to them and the environment.
"""

from __future__ import annotations

import contextlib
import json
import multiprocessing
import random
import signal
import threading
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from typing import Any
from unittest.mock import patch

import pytest

from cja_auto_sdr import generator
from cja_auto_sdr.core.constants import DEFAULT_RETRY_CONFIG
from cja_auto_sdr.pipeline.batch import BatchProcessor
from tests.contract_harness import (
    DV_ID,
    DV_ID_2,
    FakeOrg,
    Workspace,
    data_view,
    healthy_org,
    run_cli,
    run_cli_subprocess,
)

ENDINGS = ("works", "is refused by the API", "raises an exception")


class RandomOrder:
    """Gives each data view an ending, and lets the workers that run together end in a random order."""

    def __init__(self, choice: random.Random, ids: list[str], workers: int):
        self.endings = {dv_id: choice.choice(ENDINGS) for dv_id in ids}
        # One of the first workers fails, so that others are running and waiting at that moment.
        self.endings[choice.choice(ids[:workers])] = choice.choice(ENDINGS[1:])
        self.rank = {dv_id: choice.random() for dv_id in ids}
        self.together = set(ids[:workers])
        self.all_started = threading.Barrier(workers)
        self.running: set[str] = set()
        self.started: list[str] = []
        self.change = threading.Condition()
        self._patch = patch.object(generator, "process_single_dataview_worker", self._work)

    def _work(self, arguments: Any) -> Any:
        dv_id = arguments.data_view_id
        with self.change:
            self.started.append(dv_id)
            self.running.add(dv_id)
        try:
            if dv_id in self.together:
                self.all_started.wait(timeout=30)
            if self.endings[dv_id] == "raises an exception":
                raise RuntimeError("injected worker failure")
            return self._real(arguments)
        finally:
            with self.change:
                self.change.wait_for(lambda: self.rank[dv_id] == min(self.rank[other] for other in self.running), 30)
                self.running.remove(dv_id)
                self.change.notify_all()

    def start(self) -> None:
        self._real = generator.process_single_dataview_worker
        self._patch.start()

    def stop(self) -> None:
        self._patch.stop()


def _org(ids: list[str], refused: list[str]) -> FakeOrg:
    org = healthy_org()
    org.data_views = [data_view(dv_id, f"View {dv_id}") for dv_id in ids]
    org.metrics = dict.fromkeys(ids, org.metrics[DV_ID])
    org.dimensions = dict.fromkeys(ids, org.dimensions[DV_ID])
    org.failures = {
        rf"/data/dataviews/{dv_id}(/|$)": {"status": 403, "body": {"statusCode": 403, "message": "injected failure"}}
        for dv_id in refused
    }
    return org


@pytest.mark.parametrize("options", [(), ("--continue-on-error",)], ids=["stop", "continue"])
def test_a_batch_accounts_for_every_data_view(options, tmp_path):
    problems = []
    for seed in range(5):
        choice = random.Random(seed)
        ids = [f"dv_batch_{letter}" for letter in "abcde"]
        workers = choice.choice((2, 3))
        order = RandomOrder(choice, ids, workers)
        org = _org(ids, [dv_id for dv_id, ending in order.endings.items() if ending == ENDINGS[1]])
        workspace = Workspace.create(tmp_path / str(seed))
        argv = ["--batch", *ids, "--workers", str(workers), "--format", "json", "--skip-validation", "--quiet"]
        result = run_cli(
            [*argv, "--run-summary-json", "summary.json", *options], workspace, org=org, patches=[lambda o=order: o]
        )
        assert "summary.json" in result.written, result.describe()
        summary = json.loads(result.written["summary.json"].read_text(encoding="utf-8"))
        rows = {row["data_view_id"]: row for row in summary["results"]}
        works = {dv_id for dv_id, ending in order.endings.items() if ending == "works"}
        on_disk = {dv_id for dv_id in ids for name in result.written if f"{dv_id}_SDR" in name}
        for wrong, text in (
            (Counter(row["data_view_id"] for row in summary["results"]) != Counter(order.started),
             f"started {sorted(order.started)}, but the results name {sorted(rows)}"),
            (bool(options) and set(order.started) != set(ids), "--continue-on-error did not start every data view"),
            ({dv_id for dv_id, row in rows.items() if row["success"]} != works & set(order.started),
             f"these work: {sorted(works & set(order.started))}, and the summary has another list"),
            (on_disk - {dv_id for dv_id, row in rows.items() if row["output_files"]},
             f"files on disk for {sorted(on_disk)}, and not each has a result"),
            (summary["inputs"]["resolved_data_views"] != ids, "the summary does not name every requested data view"),
            (summary["result_counts"]["successful"] + summary["result_counts"]["failed"] != len(order.started),
             f"counts {summary['result_counts']} for {len(order.started)} started data views"),
            (set(ids) - set(order.started) - {dv_id for dv_id in ids if f'"{dv_id} - not processed' in result.stderr},
             f"only {sorted(order.started)} started, and stderr does not name the others"),
            (result.exit_code != 1, f"exit code {result.exit_code} although a data view failed"),
        ):  # fmt: skip
            if wrong:
                problems.append(f"seed {seed}, {workers} workers: {text}")
    assert not problems, (
        "After a stop, cancel what waits and record the result of what still runs. Each data view that started "
        "has one result:\n" + "\n".join(problems)
    )


def test_the_retry_options_reach_the_worker_processes(tmp_path):
    """A worker process imports the package again, so a value that was set in a module does not arrive."""
    workspace = Workspace.create(tmp_path)
    org = healthy_org()
    org.failures = {rf"/data/dataviews/{DV_ID}/metrics": {"raise": "ConnectionError"}}
    result = run_cli_subprocess(
        [
            *("--batch", DV_ID, DV_ID_2, "--workers", "2", "--format", "json", "--continue-on-error"),
            *("--max-retries", "1", "--retry-base-delay", "0.001", "--retry-max-delay", "0.002"),
        ],
        workspace,
        org=org,
    )
    assert DEFAULT_RETRY_CONFIG["max_retries"] != 1, (
        "The option must differ from the default, or this test sees nothing."
    )
    text = result.stdout + result.stderr + "".join(p.read_text("utf-8") for p in workspace.root.glob("logs/*"))
    assert "All 2 attempts failed for getMetrics" in text, (
        "--max-retries 1 must give 2 attempts in a worker process too. Send the option in WorkerArgs or in the "
        f"environment, and do not change a value of a module.\n{result.describe()}"
    )


class InterruptedWhileItFills(ThreadPoolExecutor):
    """Presses Ctrl+C while the batch still fills its queue. The first job goes on when the pool shuts down."""

    count = 0

    def __init__(self, max_workers: int):
        super().__init__(max_workers)
        self.shuts_down = threading.Event()

    def submit(self, function: Any, /, *args: Any, **kwargs: Any) -> Any:
        self.count += 1
        if self.count == 3:
            signal.raise_signal(signal.SIGINT)
        return super().submit(self._run, function, *args)

    def _run(self, function: Any, *args: Any) -> Any:
        self.shuts_down.wait(30)
        return function(*args)

    def shutdown(self, wait: bool = True, *, cancel_futures: bool = False) -> None:
        super().shutdown(wait=False, cancel_futures=cancel_futures)
        self.shuts_down.set()
        super().shutdown(wait=wait)


def test_ctrl_c_while_the_queue_fills_cancels_the_queue(tmp_path, monkeypatch):
    started = []

    def _work(arguments: Any) -> None:
        started.append(arguments.data_view_id)
        raise RuntimeError("injected worker failure")

    monkeypatch.setattr(generator, "ProcessPoolExecutor", InterruptedWhileItFills)
    monkeypatch.setattr(generator, "process_single_dataview_worker", _work)
    monkeypatch.chdir(tmp_path)
    batch = BatchProcessor(output_dir=str(tmp_path), workers=1, continue_on_error=True, quiet=True)
    old = signal.signal(signal.SIGINT, signal.default_int_handler)
    try:
        with pytest.raises(KeyboardInterrupt):
            batch.process_batch([f"dv_many_{number}" for number in range(40)])
    finally:
        signal.signal(signal.SIGINT, old)
    assert len(started) <= 1, f"{len(started)} of 40 data views ran after Ctrl+C. Use cancel_on_error() for the pool."


BATCH_ENDS: dict[str, Any] = {
    "the workers fail": RuntimeError("injected worker failure"),
    "Ctrl+C": KeyboardInterrupt(),
    "the output folder cannot be made": None,
}


@pytest.mark.parametrize("end", BATCH_ENDS)
def test_no_process_is_left_when_a_batch_ends(end, tmp_path, monkeypatch):
    """The shared cache is a process of its own. A caller of the library lives on after the batch."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(generator, "ProcessPoolExecutor", ThreadPoolExecutor)
    before = set(multiprocessing.active_children())
    folder = tmp_path / "output"
    if BATCH_ENDS[end] is None:
        folder.write_text("a file, and not a folder", encoding="utf-8")

    def _work(_arguments: Any) -> None:
        raise BATCH_ENDS[end]

    monkeypatch.setattr(generator, "process_single_dataview_worker", _work)
    real, caches = generator.SharedValidationCache, []

    def _cache(*args: Any, **kwargs: Any) -> Any:
        caches.append(real(*args, **kwargs))
        return caches[-1]

    monkeypatch.setattr(generator, "SharedValidationCache", _cache)
    options: dict[str, Any] = {"output_dir": str(folder), "workers": 1, "shared_cache": True, "enable_cache": True}
    with contextlib.suppress(KeyboardInterrupt, generator.OutputError):
        BatchProcessor(**options, quiet=True).process_batch([DV_ID, DV_ID_2])
    left = set(multiprocessing.active_children()) - before
    for cache in caches:
        cache.shutdown()
    if BATCH_ENDS[end] is not None:
        assert caches, "The batch did not use a shared cache, so this test proves nothing."
    assert not left, (
        f"The batch ended because {end}, and {len(left)} process(es) still run. Start the shared cache last, and shut "
        "it down in a finally block."
    )
