"""Run the real CLI against a fake Adobe API and collect everything that a user can see.

The contract tests (``test_contract_*.py``) use this module. Only the HTTP transport is
replaced. The argument parser, the credential lookup, the real ``cjapy`` client with its
paging, the retry layer, the pipeline and every writer run as they do for a user. A bug
in the way two of these parts fit together is therefore visible here, and a new mode or
format needs no new mock.

Three parts:

* ``FakeOrg``: the data of one organization. ``healthy_org()``, ``hostile_org()`` and
  ``empty_org()`` build the three standard ones.
* ``MODES``: one or more command lines for every ``RunMode`` of the CLI.
  ``test_contract_harness.py`` fails when a run mode has no entry.
* ``run_cli()``: runs one command line and returns a ``CliResult``.

``run_cli_subprocess()`` does the same in a new process. It is slower, and it is needed
only for output of worker processes, for hash seeds and for signals.
"""

from __future__ import annotations

import argparse
import builtins
import copy
import functools
import inspect
import io
import json
import locale
import logging
import os
import re
import shutil
import stat
import subprocess
import sys
import threading
import traceback
from collections.abc import Callable, Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from unittest.mock import patch
from urllib.parse import unquote, urlparse

import requests

from tests.logging_isolation import restore_logging_state, snapshot_logging_state

CREDENTIALS = {
    "org_id": "0123456789ABCDEF01234567@AdobeOrg",
    "client_id": "0123456789abcdef0123456789abcdef",
    "secret": "p8e-contract-test-value",
    "scopes": "openid,AdobeID,read_organizations,additional_info.projectedProductContext",
}
ACCESS_TOKEN = "contract-token-4f1e9c"
DV_ID = "dv_contract_one"
DV_ID_2 = "dv_contract_two"
ORG_FILE_VARIABLE = "CJA_CONTRACT_ORG_FILE"
START_METHOD_VARIABLE = "CJA_CONTRACT_START_METHOD"
"""How ``run_cli_subprocess`` starts the worker processes of a batch, for example ``spawn`` as on Windows."""
SITE_DIR = Path(__file__).parent / "contract_site"
NO_GIT_HOOKS = "git_template"
"""An empty folder. ``git init`` then copies no sample hooks. Windows drops a variable that is empty."""

# ---------------------------------------------------------------------------
# Data
# ---------------------------------------------------------------------------


@dataclass
class FakeOrg:
    """The rows that the fake API serves. All rows are plain JSON values, as on the wire."""

    data_views: list[dict[str, Any]] = field(default_factory=list)
    metrics: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    dimensions: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    calculated_metrics: list[dict[str, Any]] = field(default_factory=list)
    segments: list[dict[str, Any]] = field(default_factory=list)
    connections: list[dict[str, Any]] = field(default_factory=list)
    failures: dict[str, dict[str, Any]] = field(default_factory=dict)
    """Regular expression of a URL path -> ``{"status": 500, "body": {...}}``, ``{"raise": "ConnectionError"}`` or ``{"delay": 5}``."""
    not_in_listing: list[str] = field(default_factory=list)
    """Fields that the list of data views leaves out. A request for one data view still returns them."""
    sends_everything: bool = False
    """True for an API that also sends the fields that nobody asked for. The real one sends them only on request."""

    def clone(self) -> FakeOrg:
        return copy.deepcopy(self)

    def fail(self, path_pattern: str, **answer: Any) -> FakeOrg:
        """Return a copy in which every request whose path matches gets *answer*."""
        clone = self.clone()
        clone.failures[path_pattern] = answer
        return clone

    def to_json(self) -> str:
        return json.dumps(self.__dict__)

    @classmethod
    def from_json(cls, text: str) -> FakeOrg:
        return cls(**json.loads(text))


OWNER = {"imsUserId": "1234@AdobeID", "ownerId": "1234@AdobeID", "name": "Owner One", "type": "imsUser"}


def data_view(dv_id: str, name: Any, **extra: Any) -> dict[str, Any]:
    row = {
        "id": dv_id,
        "name": name,
        "description": f"Description of {dv_id}",
        "owner": dict(OWNER),
        "isDeleted": False,
        "parentDataGroupId": "dg_connection_one",
        "segmentList": [],
        "currentTimezoneOffset": 0,
        "timezoneDesignator": "UTC",
        "modifiedDate": "2026-03-02T10:00:00Z",
        "createdDate": "2026-01-02T10:00:00Z",
        "organization": CREDENTIALS["org_id"],
        "curationEnabled": True,
        "containerNames": {"hit": "Event", "visit": "Session", "visitor": "Person"},
    }
    row.update(extra)
    return row


def component(kind: str, short: str, name: Any, **extra: Any) -> dict[str, Any]:
    """One row of the metrics or dimensions endpoint. *kind* is ``metrics`` or ``dimensions``."""
    row = {
        "id": f"{kind}/{short}",
        "name": name,
        "title": name,
        "description": f"Description of {short}",
        "type": "int" if kind == "metrics" else "string",
        "sourceFieldId": short,
        "sourceFieldName": short,
        "sourceFieldType": "string",
        "schemaType": "string",
        "schemaPath": f"web.{short}",
        "dataSetType": "event",
        "tableName": "events",
        "segmentable": True,
        "hidden": False,
        "hideFromReporting": False,
        "required": False,
        "approved": True,
        "favorite": False,
        "tags": [],
        "precision": 0,
    }
    row.update(extra)
    return row


def _metric_node(short: str) -> dict[str, Any]:
    return {"func": "metric", "name": f"metrics/{short}"}


def _event_predicate(func: str, dimension: str, value: str) -> dict[str, Any]:
    return {"func": func, "val": {"func": "attr", "name": f"dimensions/{dimension}"}, "str": value, "description": ""}


def calculated_metric(cm_id: str, name: Any, formula: dict[str, Any], dv_id: str = DV_ID, **extra: Any) -> dict:
    row = {
        "id": cm_id,
        "name": name,
        "description": f"Description of {cm_id}",
        "dataId": dv_id,
        "dataName": "Contract One",
        "owner": {"id": 1, "name": "Owner One", "login": "owner@example.com"},
        "ownerFullName": "Owner One",
        "polarity": "positive",
        "precision": 2,
        "type": "decimal",
        "definition": {"func": "calc-metric", "version": [1, 0, 0], "formula": formula},
        "approved": True,
        "favorite": False,
        "tags": [{"id": 1, "name": "tag one"}],
        "shares": [],
        "created": "2026-01-02T10:00:00Z",
        "modified": "2026-03-02T10:00:00Z",
    }
    row.update(extra)
    return row


def segment(seg_id: str, name: Any, pred: dict[str, Any], dv_id: str = DV_ID, **extra: Any) -> dict[str, Any]:
    row = {
        "id": seg_id,
        "name": name,
        "description": f"Description of {seg_id}",
        "dataId": dv_id,
        "dataName": "Contract One",
        "owner": {"id": 1, "name": "Owner One", "login": "owner@example.com"},
        "ownerFullName": "Owner One",
        "definition": {
            "func": "segment",
            "version": [1, 0, 0],
            "container": {"func": "container", "context": "visits", "pred": pred},
        },
        "approved": True,
        "favorite": False,
        "tags": [],
        "shares": [],
        "createdDate": "2026-01-02T10:00:00Z",
        "modified": "2026-03-02T10:00:00Z",
    }
    row.update(extra)
    return row


_DERIVED_FIELD = [
    {"func": "raw-field", "id": "web.page", "label": "page"},
    {
        "func": "match",
        "field": "web.page",
        "branches": [
            {"pred": {"func": "contains", "str": "home"}, "map-to": "Home"},
            {"pred": {"func": "true"}, "map-to": "Other"},
        ],
        "#rule_name": "Page type",
        "#rule_id": "1",
        "#rule_type": "caseWhen",
    },
]


def healthy_org() -> FakeOrg:
    """Two data views that share most components, with every kind of inventory item."""
    metrics = [
        component("metrics", "orders", "Orders"),
        component("metrics", "revenue", "Revenue", type="currency", precision=2),
        component("metrics", "visits", "Sessions", description=""),
    ]
    dimensions = [
        component("dimensions", "page", "Page"),
        component("dimensions", "campaign", "Campaign"),
        component(
            "dimensions",
            "page_type",
            "Page Type",
            dataSetType="event",
            sourceFieldType="derived",
            fieldDefinition=copy.deepcopy(_DERIVED_FIELD),
        ),
    ]
    ratio = {"func": "divide", "col1": _metric_node("revenue"), "col2": _metric_node("orders")}
    filtered = {
        "func": "segment",
        "metric": _metric_node("orders"),
        "pred": {"func": "segment-ref", "segment-id": "s_contract_one"},
    }
    calculated = [
        calculated_metric("cm_contract_one", "Average order", ratio),
        calculated_metric("cm_contract_two", "Campaign orders", filtered),
    ]
    segments = [
        segment("s_contract_one", "Campaign sessions", _event_predicate("streq", "campaign", "spring")),
        segment(
            "s_contract_two",
            "Home or product",
            {
                "func": "or",
                "preds": [_event_predicate("contains", "page", "home"), _event_predicate("streq", "page", "product")],
            },
        ),
    ]
    for row in [*calculated, *segments]:
        twin = copy.deepcopy(row)
        twin["id"] += "_b"
        twin["dataId"] = DV_ID_2
        (calculated if row["id"].startswith("cm_") else segments).append(twin)
    return FakeOrg(
        data_views=[data_view(DV_ID, "Contract One"), data_view(DV_ID_2, "Contract Two")],
        metrics={DV_ID: metrics, DV_ID_2: copy.deepcopy(metrics[:2])},
        dimensions={DV_ID: dimensions, DV_ID_2: copy.deepcopy(dimensions[:2])},
        calculated_metrics=calculated,
        segments=segments,
        connections=[
            {
                "id": "dg_connection_one",
                "name": "Connection One",
                "ownerFullName": "Owner One",
                "dataSets": [{"id": "ds_1", "datasetId": "ds_1", "name": "Web events", "type": "event"}],
            }
        ],
    )


LONG_TEXT = "long " * 8000
"""More text than an Excel cell (32,767 characters) and a Notion callout (2,000 characters) can hold."""

HOSTILE_TEXTS: dict[str, Any] = {
    "null": None,
    "empty": "",
    "blank": " \t ",
    "formula": "=1+1",
    "html": "<script>alert(1)</script>&amp;",
    "markdown": "a|b\\|c `d` *e* [f](g)",
    "newline": "first\nsecond\r\nthird",
    "csv": 'quote " comma , semicolon ;',
    "url": "mailto:someone@example.com",
    "path": "../up/and\\down:*?<>|",
    "unicode": "\u540d\u524d \U0001f600 \u0645\u0631\u062d\u0628\u0627 e\u0301",
    "nan_word": "nan",
    "digits": "007",
}
"""Values that are legal in the CJA API and that broke an output in the past."""


def hostile_org() -> FakeOrg:
    """The healthy organization with one more item of each kind for each hostile text.

    Each text is used as name, title, description and owner name. Keys are also left out
    for some rows, because pandas then fills NaN for them, and one row in each list has
    only an ID.
    """
    org = healthy_org()
    for key, text in HOSTILE_TEXTS.items():
        extra = {"title": text, "description": text}
        for kind, table in (("metrics", org.metrics), ("dimensions", org.dimensions)):
            table[DV_ID].append(component(kind, f"hostile_{key}", text, **extra))
        owner = {"id": 2, "name": text, "login": None}
        org.calculated_metrics.append(
            calculated_metric(f"cm_{key}", text, _metric_node("orders"), description=text, owner=owner)
        )
        predicate = _event_predicate("streq", "page", text if isinstance(text, str) else "")
        org.segments.append(segment(f"s_{key}", text, predicate, description=text, owner=owner))
        org.data_views.append(data_view(f"dv_hostile_{key}", text, description=text, owner={"name": text}))
        org.metrics[f"dv_hostile_{key}"] = [component("metrics", "orders", text)]
        org.dimensions[f"dv_hostile_{key}"] = [component("dimensions", "page", text)]
    org.metrics[DV_ID].append(component("metrics", "hostile_long", LONG_TEXT, title=LONG_TEXT, description=LONG_TEXT))
    # All of them miss a description, so one quality issue lists more IDs than any cell or block can hold.
    org.metrics[DV_ID] += [
        component("metrics", f"long_{number}_{'x' * 3000}", f"Long {number}", description=None) for number in range(12)
    ]
    org.metrics[DV_ID].append({"id": "metrics/only_id"})
    org.dimensions[DV_ID].append({"id": "dimensions/only_id"})
    org.data_views.append({"id": "dv_only_id"})
    org.metrics["dv_only_id"] = [{"id": "metrics/only_id"}]
    org.dimensions["dv_only_id"] = [{"id": "dimensions/only_id"}]
    bare = {"func": "calc-metric", "version": [1, 0, 0], "formula": _metric_node("orders")}
    org.calculated_metrics.append({"id": "cm_only_id", "dataId": DV_ID, "definition": bare})
    org.segments.append({"id": "s_only_id", "dataId": DV_ID, "definition": org.segments[0]["definition"]})
    org.connections.append({"id": "dg_only_id"})
    org.connections.append({"id": "dg_null", "name": None, "ownerFullName": None, "dataSets": None})
    return org


def empty_org() -> FakeOrg:
    """Data views that exist and hold nothing."""
    return FakeOrg(
        data_views=[data_view(DV_ID, "Contract One"), data_view(DV_ID_2, "Contract Two")],
        metrics={DV_ID: [], DV_ID_2: []},
        dimensions={DV_ID: [], DV_ID_2: []},
    )


# ---------------------------------------------------------------------------
# HTTP
# ---------------------------------------------------------------------------


def exception_type(name: str) -> type[BaseException]:
    """The exception class for a name in ``FakeOrg.failures``: one of ``requests``, else a built-in one.

    A client does not raise only ``requests`` errors. The real ``cjapy`` raises ``KeyError``
    or ``TypeError`` for an answer that it did not expect.
    """
    return getattr(requests.exceptions, name, None) or getattr(builtins, name)


DELAY_MARKER_VARIABLE = "CJA_CONTRACT_DELAY_MARKER"
"""A file with this path is made when a slow request starts, so that a test can wait for it."""


class UnroutedRequestError(AssertionError):
    """The CLI asked for a URL that the fake API does not know."""


ALWAYS_SENT = {"id", "name"}
_CJAPY_METHODS = {
    "metrics": "getMetrics",
    "dimensions": "getDimensions",
    "dataviews": "getDataViews",
    "connections": "getConnections",
    "calculatedmetrics": "getCalculatedMetrics",
    "segments": "getSegments",
    "filters": "getFilters",
}
_ALSO_ON_REQUEST = {"connections": {"ownerFullName", "schemaInfo"}}
"""Fields that Adobe sends only on request, and that the list in cjapy does not have."""


@functools.cache
def fields_on_request(kind: str) -> frozenset[str]:
    """The fields of an endpoint that Adobe sends only when ``expansion`` names them, as cjapy lists them."""
    import cjapy

    source = inspect.getsource(getattr(cjapy.CJA, _CJAPY_METHODS[kind]))
    listed = {name for text in re.findall(r"\"((?:\w+,)+\w+)\"", source) for name in text.split(",")}
    if len(listed) < 5:
        raise AssertionError(f"No list of fields for {kind} in cjapy any more. Correct fields_on_request().")
    return frozenset((listed | _ALSO_ON_REQUEST.get(kind, set())) - ALWAYS_SENT)


class FakeAdobe:
    """Answers the requests that the real ``cjapy`` client sends."""

    def __init__(self, org: FakeOrg):
        self.org = org
        self.requests: list[tuple[str, str]] = []
        self.sign_ins: list[dict[str, str]] = []
        """The credential of each token request, as Adobe gets it."""
        self.org_ids: set[str] = set()
        """The organization IDs in the headers of the API calls."""
        self._lock = threading.Lock()

    def _requested(self, kind: str, rows: list[dict[str, Any]], params: dict[str, Any]) -> list[dict[str, Any]]:
        """The rows as Adobe sends them: hidden components and most fields only when the request asks for them."""
        if kind in ("metrics", "dimensions") and params.get("includeType") != "hidden":
            rows = [row for row in rows if not row.get("hidden")]
        if self.org.sends_everything:
            return rows
        left_out = fields_on_request(kind) - set(str(params.get("expansion") or "").split(","))
        return [{key: value for key, value in row.items() if key not in left_out} for row in rows]

    def _page(self, kind: str, rows: list[dict[str, Any]], params: dict[str, Any]) -> dict[str, Any]:
        """One page, as the CJA API sends it: ``lastPage``, and never ``last`` (pitchmuc/cjapy#34)."""
        rows = self._requested(kind, rows, params)
        limit, page = int(params.get("limit", 1000)), int(params.get("page", 0))
        part = rows[page * limit : (page + 1) * limit]
        return {
            "content": copy.deepcopy(part),
            "number": page,
            "size": limit,
            "numberOfElements": len(part),
            "totalElements": len(rows),
            "totalPages": max(1, -(-len(rows) // limit)),
            "firstPage": page == 0,
            "lastPage": (page + 1) * limit >= len(rows),
        }

    def _route(self, path: str, params: dict[str, Any]) -> tuple[int, Any]:
        org = self.org
        if path.endswith("/ims/token/v3"):
            return 200, {"access_token": ACCESS_TOKEN, "expires_in": 86399, "token_type": "bearer"}
        if match := re.search(r"/data/dataviews/([^/]+)/(metrics|dimensions)$", path):
            dv_id, kind = match.groups()
            table = getattr(org, kind)
            if dv_id in table:
                return 200, self._page(kind, table[dv_id], params)
            return 404, {"statusCode": 404, "errorCode": "not_found", "message": f"Data view {dv_id} not found"}
        if match := re.search(r"/data/dataviews/([^/]+)$", path):
            for row in org.data_views:
                if row["id"] == match[1]:
                    return 200, copy.deepcopy(self._requested("dataviews", [row], params)[0])
            return 404, {"statusCode": 404, "errorCode": "not_found", "message": f"Data view {match[1]} not found"}
        if match := re.search(r"/data/connections/([^/]+)$", path):
            for row in org.connections:
                if row["id"] == match[1]:
                    return 200, copy.deepcopy(self._requested("connections", [row], params)[0])
            return 404, {"statusCode": 404, "errorCode": "not_found", "message": "Connection not found"}
        for suffix, rows in (
            ("/data/dataviews", [{k: v for k, v in r.items() if k not in org.not_in_listing} for r in org.data_views]),
            ("/data/connections", org.connections),
            ("/calculatedmetrics", org.calculated_metrics),
            ("/segments", org.segments),
            ("/filters", org.segments),
        ):
            if path.endswith(suffix):
                wanted = params.get("dataIds")
                chosen = [row for row in rows if wanted in (None, row.get("dataId"))]
                return 200, self._page(suffix.rpartition("/")[2], chosen, params)
        raise UnroutedRequestError(f"No route for {path} with {params}. Add it to FakeAdobe._route.")

    def request(self, method: str, url: str, params: dict[str, Any] | None = None) -> requests.Response:
        path = unquote(urlparse(url).path)
        with self._lock:
            self.requests.append((method.upper(), path))
        for pattern, answer in self.org.failures.items():
            if re.search(pattern, path):
                if "delay" in answer:
                    if marker := os.environ.get(DELAY_MARKER_VARIABLE):
                        Path(marker).touch()
                    threading.Event().wait(answer["delay"])
                    break
                if error := answer.get("raise"):
                    raise exception_type(error)(answer.get("text", f"contract test: {error}"))
                return self._response(url, int(answer["status"]), answer.get("body"))
        return self._response(url, *self._route(path, params or {}))

    def credentials(self) -> list[dict[str, str]]:
        """Each different credential of this run. The organization ID is there once an API call was made."""
        names = {"client_id": "client_id", "client_secret": "secret", "scope": "scopes"}
        found: list[dict[str, str]] = []
        for request in self.sign_ins:
            used = {name: request[field] for field, name in names.items() if field in request}
            if len(self.org_ids) == 1:
                used["org_id"] = next(iter(self.org_ids))
            if used not in found:
                found.append(used)
        return found

    @staticmethod
    def _response(url: str, status: int, body: Any) -> requests.Response:
        response = requests.Response()
        response.status_code = status
        response.url = url
        response.headers["Content-Type"] = "application/json"
        response._content = (body if isinstance(body, str) else json.dumps(body)).encode("utf-8")
        response.request = requests.Request("GET", url).prepare()
        return response

    @contextmanager
    def installed(self) -> Iterator[FakeAdobe]:
        """Send every ``requests`` call of this process to this object."""
        fake = self

        def _request(_session: requests.Session, method: str, url: str, **kwargs: Any) -> requests.Response:
            if isinstance(data := kwargs.get("data"), dict) and "client_secret" in data:
                fake.sign_ins.append(dict(data))
            for headers in (_session.headers, kwargs.get("headers") or {}):
                if org_id := headers.get("x-gw-ims-org-id"):
                    fake.org_ids.add(str(org_id))
            return fake.request(method, url, kwargs.get("params"))

        with patch.object(requests.Session, "request", _request):
            yield self


# ---------------------------------------------------------------------------
# Command lines
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Mode:
    """One command line for a run mode. ``argv`` may name the files that ``Workspace`` prepares."""

    name: str
    run_mode: str
    argv: tuple[str, ...]
    network: bool = True
    """False when the mode never calls Adobe. The harness then fails on any request."""
    subprocess_only: bool = False


MODES: tuple[Mode, ...] = (
    Mode("sdr", "sdr", (DV_ID, "--include-all-inventory")),
    Mode("sdr_inventory_only", "sdr", (DV_ID, "--include-segments", "--include-calculated", "--inventory-only")),
    Mode("quality_report", "sdr", (DV_ID, "--quality-report", "json")),
    Mode("batch", "sdr", ("--batch", DV_ID, DV_ID_2, "--include-segments", "--include-calculated")),
    Mode("dry_run", "dry_run", (DV_ID, "--dry-run")),
    Mode("inventory_summary", "inventory_summary", (DV_ID, "--include-all-inventory", "--inventory-summary")),
    Mode("stats", "stats", (DV_ID, DV_ID_2, "--stats")),
    Mode("list_dataviews", "discovery", ("--list-dataviews",)),
    Mode("list_connections", "discovery", ("--list-connections",)),
    Mode("list_datasets", "discovery", ("--list-datasets",)),
    Mode("describe_dataview", "discovery", ("--describe-dataview", DV_ID)),
    Mode("list_metrics", "discovery", ("--list-metrics", DV_ID)),
    Mode("list_dimensions", "discovery", ("--list-dimensions", DV_ID)),
    Mode("list_segments", "discovery", ("--list-segments", DV_ID)),
    Mode("list_calculated_metrics", "discovery", ("--list-calculated-metrics", DV_ID)),
    Mode("diff", "diff", ("--diff", DV_ID, DV_ID_2)),
    Mode("snapshot", "snapshot", (DV_ID, "--snapshot", "new_snapshot.json")),
    Mode("diff_snapshot", "diff_snapshot", (DV_ID, "--diff-snapshot", "{snapshot}")),
    Mode("compare_with_prev", "diff_snapshot", (DV_ID, "--compare-with-prev", "--snapshot-dir", "{snapshot_dir}")),
    Mode(
        "compare_snapshots", "compare_snapshots", ("--compare-snapshots", "{snapshot}", "{snapshot_2}"), network=False
    ),
    Mode("list_snapshots", "list_snapshots", ("--list-snapshots", "--snapshot-dir", "{snapshot_dir}"), network=False),
    Mode(
        "prune_snapshots",
        "prune_snapshots",
        ("--prune-snapshots", "--keep-last", "1", "--snapshot-dir", "{snapshot_dir}"),
        network=False,
    ),
    Mode("org_report", "org_report", ("--org-report", "--include-names", "--include-metadata")),
    Mode("org_stats", "org_report", ("--org-report", "--org-stats")),
    Mode("list_org_snapshots", "org_report_snapshots", ("--list-org-report-snapshots",), network=False),
    Mode(
        "inspect_org_snapshot",
        "org_report_snapshots",
        ("--inspect-org-report-snapshot", "{org_snapshot}"),
        network=False,
    ),
    Mode(
        "prune_org_snapshots",
        "org_report_snapshots",
        (
            "--prune-org-report-snapshots",
            "--org-report-snapshot-org",
            CREDENTIALS["org_id"],
            "--org-report-keep-last",
            "1",
        ),
        network=False,
    ),
    Mode("show_config", "config_status", ("--show-config",), network=False),
    Mode("config_status", "config_status", ("--config-status",), network=False),
    Mode("config_json", "config_status", ("--config-json",), network=False),
    Mode("validate_config", "validate_config", ("--validate-config",)),
    Mode("sample_config", "sample_config", ("--sample-config",), network=False),
    Mode("profile_list", "profile_management", ("--profile-list",), network=False),
    Mode("profile_show", "profile_management", ("--profile-show", "contract"), network=False),
    Mode("profile_test", "profile_management", ("--profile-test", "contract")),
    Mode("profile_import", "profile_management", ("--profile-import", "imported", "config.json"), network=False),
    Mode("git_init", "git_init", ("--git-init", "--git-dir", "git_snapshots"), network=False),
    Mode("exit_codes", "exit_codes", ("--exit-codes",), network=False),
    Mode("explain_exit_code", "explain_exit_code", ("--explain-exit-code", "2"), network=False),
    Mode("completion", "completion", ("--completion", "bash"), network=False),
    Mode("notion_print_schema", "notion_print_schema", ("--notion-print-database-schema",), network=False),
    Mode("notion_repair_database", "notion_repair_database", ("--notion-repair-database",)),
    Mode("notion_prune_orphans", "notion_prune_orphans", ("--notion-prune-orphans",)),
    Mode("push_to_notion", "push_to_notion", ("--push-to-notion", "{sdr_json}")),
    Mode("watch", "watch", ("--watch", DV_ID, "--interval", "1h"), subprocess_only=True),
)

MODES_BY_NAME = {mode.name: mode for mode in MODES}


def mode_ids(modes: Iterable[Mode]) -> list[str]:
    return [mode.name for mode in modes]


# ---------------------------------------------------------------------------
# Runner
# ---------------------------------------------------------------------------


@dataclass
class CliResult:
    """What one run of the CLI left behind."""

    argv: tuple[str, ...]
    exit_code: int
    stdout: str
    stderr: str
    written: dict[str, Path]
    """Files that are new or changed, as relative path with ``/`` on every system -> absolute path."""
    requests: list[tuple[str, str]] = field(default_factory=list)
    credentials: list[dict[str, str]] = field(default_factory=list)
    """Each different credential that reached Adobe, with the field names of ``CREDENTIALS``."""
    escaped: BaseException | None = None
    """An exception that left ``main()``. A user sees it as a traceback."""

    @property
    def command(self) -> str:
        return "cja_auto_sdr " + " ".join(self.argv)

    def describe(self) -> str:
        """The run in a form that is useful in an assertion message."""
        text = f"$ {self.command}\nexit {self.exit_code}, wrote {sorted(self.written)}"
        text += f"\n--- stdout ---\n{self.stdout[-1500:]}\n--- stderr ---\n{self.stderr[-3000:]}"
        if self.escaped is not None:
            text += "\n--- escaped ---\n" + "".join(traceback.format_exception(self.escaped)[-6:])
        return text


def with_slashes(text: str, separator: str = os.sep) -> str:
    """Return *text* with ``/`` in its paths, so that one rule fits the paths of every system.

    JSON and ``repr()`` double the backslash of a Windows path, and a JSON log record of such a text doubles it again.
    Use this for a comparison or a search only: other backslashes change too.
    """
    return text if separator == "/" else re.sub(rf"{re.escape(separator)}+", "/", text)


def _writable_after_all(delete: Callable[[Path], None], path: Path) -> None:
    """Delete, and once more without the read-only flag. Git sets it on its objects, and Windows then deletes nothing."""
    try:
        delete(path)
    except PermissionError:
        for file in (path, *path.rglob("*")):
            if not file.is_symlink():
                file.chmod(file.stat().st_mode | stat.S_IWUSR)
        delete(path)


def remove_file(path: Path) -> None:
    _writable_after_all(os.unlink, path)


def remove_tree(path: Path) -> None:
    _writable_after_all(shutil.rmtree, path)


def _snapshot_tree(root: Path) -> dict[str, tuple[int, int, int]]:
    state = {}
    for path in root.rglob("*"):
        if path.is_file() and ".git" not in path.parts:
            info = path.stat()
            state[path.relative_to(root).as_posix()] = (info.st_mtime_ns, info.st_size, info.st_ino)
    return state


_INPUT_FILES: dict[str, bytes] = {}


@dataclass
class Workspace:
    """A folder with credentials and, on demand, the input files that some modes need."""

    root: Path
    home: Path

    @classmethod
    def create(cls, tmp_path: Path) -> Workspace:
        root, home = tmp_path / "work", tmp_path / "contract_home"
        root.mkdir(parents=True)
        profile = home / ".cja" / "orgs" / "contract"
        profile.mkdir(parents=True)
        (home / NO_GIT_HOOKS).mkdir()
        for path in (root / "config.json", profile / "config.json"):
            path.write_text(json.dumps(CREDENTIALS), encoding="utf-8")
            path.chmod(0o600)
        return cls(root, home)

    def expand(self, argv: Iterable[str]) -> list[str]:
        """Replace ``{snapshot}`` and the other placeholders, and make the file when it is missing."""
        return [
            re.sub(r"\{([a-z_0-9]+)\}", lambda m: str(getattr(self, f"make_{m[1]}")()), argument) for argument in argv
        ]

    def _run_once(self, target: Path, argv: Iterable[str]) -> Path:
        """Make an input file with the CLI itself. Later workspaces get a copy, because the data is always the same."""
        if not target.exists():
            arguments = tuple(argv)
            key = " ".join(arguments).replace(str(target), "TARGET")
            if key in _INPUT_FILES:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(_INPUT_FILES[key])
                return target
            result = run_cli(arguments, self, org=healthy_org())
            if not target.exists():
                raise AssertionError(f"The setup command did not write {target}.\n{result.describe()}")
            _INPUT_FILES[key] = target.read_bytes()
        return target

    def make_snapshot(self) -> Path:
        path = self.root / "inputs" / "first.json"
        return self._run_once(
            path, (DV_ID, "--snapshot", str(path), "--include-segments", "--include-calculated", "--quiet")
        )

    def make_snapshot_2(self) -> Path:
        """A second snapshot of the same data view, with one change of each kind."""
        path = self.root / "inputs" / "second.json"
        if not path.exists():
            data = json.loads(self.make_snapshot().read_text(encoding="utf-8"))
            data["metrics"][0]["description"] = "Changed"
            data["dimensions"].pop()
            path.write_text(json.dumps(data), encoding="utf-8")
        return path

    def make_snapshot_dir(self) -> Path:
        folder = self.root / "inputs" / "snapshots"
        if not folder.exists():
            folder.mkdir(parents=True)
            text = self.make_snapshot().read_text(encoding="utf-8")
            for day in ("01", "02", "03"):
                data = json.loads(text)
                data["created_at"] = f"2026-02-{day}T10:00:00+00:00"
                target = folder / f"contract_one_{DV_ID}_202602{day}_100000.json"
                target.write_text(json.dumps(data), encoding="utf-8")
        return folder

    def make_sdr_json(self) -> Path:
        path = self.root / "inputs" / "sdr.json"
        return self._run_once(path, (DV_ID, "--format", "json", "--output", str(path), "--quiet"))

    def make_org_snapshot(self) -> Path:
        path = self.root / "inputs" / "org.json"
        return self._run_once(path, ("--org-report", "--format", "json", "--output", str(path), "--quiet"))


def _environment(workspace: Workspace, env: dict[str, str] | None) -> dict[str, str]:
    kept = {
        key: value
        for key, value in os.environ.items()
        if key.upper() not in {"ORG_ID", "CLIENT_ID", "SECRET", "SCOPES", "SANDBOX", "PAGER", "OUTPUT_DIR"}
        and not key.startswith(("CJA_", "NOTION_", "LOG_", "RETRY_", "MAX_RETRIES"))
    }
    kept.update(
        HOME=str(workspace.home),
        USERPROFILE=str(workspace.home),
        MAX_RETRIES="0",
        RETRY_BASE_DELAY="0",
        NO_COLOR="1",
        COLUMNS="120",
        GIT_TEMPLATE_DIR=str(workspace.home / NO_GIT_HOOKS),
    )
    kept.update(env or {})
    return kept


PARSER_SOURCE = Path(__file__).resolve().parent.parent / "src" / "cja_auto_sdr" / "cli" / "parser.py"


@functools.cache
def _parser_variables() -> tuple[str, ...]:
    """The names in capital letters in the source of the parser. The environment variables of its defaults are in it."""
    return tuple(sorted(set(re.findall(r'"([A-Z][A-Z_]+)"', PARSER_SOURCE.read_text(encoding="utf-8")))))


def _cached_parser(build: Callable[[], argparse.ArgumentParser]) -> Callable[[], argparse.ArgumentParser]:
    """Build the parser once for each set of defaults. A run needs it more than twice, and that is a quarter of its time."""

    def cached() -> argparse.ArgumentParser:
        key = tuple(os.environ.get(name) for name in _parser_variables())
        if key not in _PARSERS:
            _PARSERS[key] = build()
        return copy.copy(_PARSERS[key])  # The fast path replaces exit() of its parser, so each call gets its own.

    return cached


_PARSERS: dict[tuple[str | None, ...], argparse.ArgumentParser] = {}


def run_cli(
    argv: Iterable[str],
    workspace: Workspace,
    *,
    org: FakeOrg | None = None,
    env: dict[str, str] | None = None,
    allow_network: bool = True,
    patches: Iterable[Callable[[], Any]] = (),
) -> CliResult:
    """Run one command line in this process and never raise for what the CLI does.

    Batch workers run as threads, so that they see the fake API. Use
    ``run_cli_subprocess`` to test what real worker processes do.
    """
    from cja_auto_sdr import __main__ as entry
    from cja_auto_sdr import generator
    from cja_auto_sdr.api import sign_in
    from cja_auto_sdr.cli import parser as parser_module

    # The first expansion can run the CLI itself, so it comes before the state is saved.
    arguments = tuple(workspace.expand(argv))
    generator._data_view_cache.clear()  # A new process starts with an empty cache.
    before = _snapshot_tree(workspace.root)
    fake = FakeAdobe(org if org is not None else healthy_org())
    out, err = io.StringIO(), io.StringIO()
    code, escaped = 0, None
    old_cwd = Path.cwd()

    def _token(fields: Any) -> tuple[int, Any]:
        fake.sign_ins.append(dict(fields))
        response = fake.request("POST", sign_in.IMS_SIGN_IN_URL)
        return response.status_code, response.json()

    logging_before = snapshot_logging_state()
    os.chdir(workspace.root)
    extra = [factory() for factory in patches]
    try:
        with (
            patch.dict(os.environ, _environment(workspace, env), clear=True),
            patch.object(sys, "argv", ["cja_auto_sdr", *arguments]),
            patch.object(sys, "stdin", io.StringIO("")),
            # A run of a user has a main module with a file, and no tracer. A worker of pytest-xdist has no such
            # file, and coverage traces. find_dotenv() of python-dotenv then searches another folder.
            patch.object(sys.modules["__main__"], "__file__", entry.__file__, create=True),
            patch.object(sys, "gettrace", lambda: None),
            patch.object(logging.root, "handlers", []),  # pytest adds handlers that hide records on stderr.
            patch.object(generator, "ProcessPoolExecutor", ThreadPoolExecutor),
            patch("cja_auto_sdr.cli.parser.build_parser", _cached_parser(parser_module.build_parser)),
            patch.object(sign_in, "post_token_request", _token),
            fake.installed(),
            redirect_stdout(out),
            redirect_stderr(err),
        ):
            for item in extra:
                item.start()
            try:
                entry.main()
            except SystemExit as exit_:
                if isinstance(exit_.code, str):
                    print(exit_.code, file=sys.stderr)
                code = exit_.code if isinstance(exit_.code, int) else int(exit_.code is not None)
            except BaseException as error:
                code, escaped = 1, error
            finally:
                for item in reversed(extra):
                    item.stop()
    finally:
        os.chdir(old_cwd)
        # A handler that this run added holds its streams, and the next run must not write there. A level that stayed
        # would hide warnings in later tests: a fixture of a module runs before conftest.py saves the state.
        restore_logging_state(logging_before)
    after = _snapshot_tree(workspace.root)
    written = {name: workspace.root / name for name, state in after.items() if before.get(name) != state}
    used = fake.credentials()
    result = CliResult(arguments, code, out.getvalue(), err.getvalue(), written, fake.requests, used, escaped)
    if not allow_network and fake.requests:
        raise AssertionError(f"This mode is marked as offline but called Adobe: {fake.requests}\n{result.describe()}")
    return result


def subprocess_environment(
    workspace: Workspace, org: FakeOrg, env: dict[str, str] | None = None, *, name: str = "org"
) -> dict[str, str]:
    """The environment in which a Python process, and every process that it starts, uses the fake API."""
    org_file = workspace.root.parent / f"{name}.json"
    org_file.write_text(org.to_json(), encoding="utf-8")
    values = _environment(workspace, env)
    values[ORG_FILE_VARIABLE] = str(org_file)
    repository = Path(__file__).resolve().parent.parent
    values["PYTHONPATH"] = os.pathsep.join([str(SITE_DIR), str(repository), str(repository / "src")])
    return values


def child_text(data: bytes, env: dict[str, str] | None = None) -> str:
    """Decode what a Python process with the extra variables *env* wrote to a pipe.

    On Windows this is not always UTF-8. An explicit encoding keeps the CLI in the state in which a user runs it.
    """
    chosen = (env or {}).get("PYTHONIOENCODING", os.environ.get("PYTHONIOENCODING", "")).partition(":")[0]
    return data.decode(chosen or locale.getpreferredencoding(False))


def run_cli_subprocess(
    argv: Iterable[str],
    workspace: Workspace,
    *,
    org: FakeOrg | None = None,
    env: dict[str, str] | None = None,
    timeout: float = 90,
) -> CliResult:
    """Run one command line in a new process. Its worker processes use the fake API too."""
    arguments = tuple(workspace.expand(argv))
    before = _snapshot_tree(workspace.root)
    done = subprocess.run(
        [sys.executable, "-m", "cja_auto_sdr", *arguments],
        cwd=workspace.root,
        env=subprocess_environment(workspace, org if org is not None else healthy_org(), env),
        capture_output=True,
        stdin=subprocess.DEVNULL,
        timeout=timeout,
    )
    after = _snapshot_tree(workspace.root)
    written = {name: workspace.root / name for name, state in after.items() if before.get(name) != state}
    return CliResult(arguments, done.returncode, child_text(done.stdout, env), child_text(done.stderr, env), written)
