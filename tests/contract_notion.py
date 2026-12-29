"""A small Notion workspace in memory that refuses what the real Notion API refuses.

``FakeNotion`` answers the HTTP requests of the real ``notion_client`` package, so the
publisher runs without a mock. It checks the documented request limits
(https://developers.notion.com/reference/request-limits). A request that is too long gets
the same ``validation_error`` as in reality.
"""

from __future__ import annotations

import json
import re
import threading
from collections.abc import Iterator
from typing import Any
from unittest.mock import patch

import httpx

MAX_TEXT = 2000
MAX_ARRAY = 100
MAX_BLOCKS_IN_REQUEST = 1000
MAX_REQUEST_BYTES = 500_000
PAGE_SIZE = 100

NOTION_ENV = {"NOTION_TOKEN": "ntn_contract_test", "NOTION_PARENT_PAGE_ID": "contract-parent-page"}


class FakeNotion:
    """Pages, blocks and databases of one workspace. Use ``patcher`` as a patch of ``run_cli``."""

    def __init__(self, *, page_size: int = PAGE_SIZE, fail_at: int = -1) -> None:
        self.page_size = page_size
        """The most entries in one answer. The real API may also send fewer than it was asked for."""
        self.fail_at = fail_at
        """The number of the request that is refused with an error that no client repeats, counted from 0."""
        self.requests: list[str] = []
        self.children: dict[str, list[dict[str, Any]]] = {}
        self.pages: dict[str, dict[str, Any]] = {}
        self.databases: dict[str, dict[str, Any]] = {}
        self.refused: list[str] = []
        self._counter = 0
        self._lock = threading.Lock()

    def patcher(self) -> Any:
        """Send every request of ``httpx``, which ``notion_client`` uses, to this object."""
        return patch.object(httpx.Client, "send", lambda _client, request, **_options: self.answer(request))

    def _new_id(self, kind: str) -> str:
        self._counter += 1
        return f"{kind}-{self._counter}"

    def answer(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else {}
        path = request.url.path.removeprefix("/v1/").strip("/")
        problem = next(self._limits(body, len(request.content)), None)
        with self._lock:
            self.requests.append(f"{request.method} {path}")
            if len(self.requests) - 1 == self.fail_at:
                status, answer = 409, {"code": "conflict_error", "message": "injected failure"}
            elif problem:
                self.refused.append(f"{request.method} {path}: {problem}")
                status, answer = 400, {"code": "validation_error", "message": problem}
            else:
                status, answer = self._route(request.method, path, body, dict(request.url.params))
        if status >= 400:
            answer = {"object": "error", "status": status, **answer}
        return httpx.Response(status, json=answer, request=request)

    def _limits(self, body: Any, size: int) -> Iterator[str]:
        if size > MAX_REQUEST_BYTES:
            yield f"the request has {size} bytes, the limit is {MAX_REQUEST_BYTES}"
        blocks = 0
        stack = [("body", body)]
        while stack:
            path, node = stack.pop()
            if isinstance(node, list):
                if len(node) > MAX_ARRAY:
                    yield f"{path} should have at most {MAX_ARRAY} elements, it has {len(node)}"
                stack.extend((f"{path}[{index}]", item) for index, item in enumerate(node))
            elif isinstance(node, dict):
                blocks += node.get("object") == "block"
                content = node.get("content")
                if isinstance(content, str) and len(content) > MAX_TEXT:
                    yield f"{path}.content.length should be at most {MAX_TEXT}, it is {len(content)}"
                if isinstance(content, str) and len(content) == MAX_TEXT and not content.endswith(("\u2026", "...")):
                    # The real API accepts this. A text of exactly this length was cut, and nothing says so.
                    yield f"{path}.content is cut at {MAX_TEXT} characters without a sign of the cut"
                if node.get("type") == "table":
                    table = node["table"]
                    width = table["table_width"]
                    if width < 1 or any(len(row["table_row"]["cells"]) != width for row in table["children"]):
                        yield f"{path}.table does not have {width} cells in each row"
                stack.extend((f"{path}.{key}", item) for key, item in node.items())
        if blocks > MAX_BLOCKS_IN_REQUEST:
            yield f"the request has {blocks} blocks, the limit is {MAX_BLOCKS_IN_REQUEST}"

    def _route(self, method: str, path: str, body: dict[str, Any], query: dict[str, str]) -> tuple[int, dict]:
        missing = 404, {"code": "object_not_found", "message": f"Could not find {path}"}
        if (method, path) == ("POST", "pages"):
            page_id = self._new_id("page")
            self.pages[page_id] = {"object": "page", "id": page_id, "archived": False, **body}
            self.children[page_id] = []
            return 200, self.pages[page_id]
        if match := re.fullmatch(r"pages/([^/]+)", path):
            page = self.pages.get(match[1])
            if page is None:
                return missing
            page["properties"] = {**page.get("properties", {}), **body.pop("properties", {})}
            page.update(body)
            return 200, page
        if match := re.fullmatch(r"blocks/([^/]+)/children", path):
            blocks = self.children.get(match[1])
            if blocks is None:
                return missing
            if method == "PATCH":
                new = [{**block, "id": self._new_id("block")} for block in body["children"]]
                blocks.extend(new)
                return 200, {"object": "list", "results": new, "has_more": False, "next_cursor": None}
            start = int(query.get("start_cursor", 0))
            more = start + self.page_size < len(blocks)
            return 200, {
                "object": "list",
                "results": blocks[start : start + self.page_size],
                "has_more": more,
                "next_cursor": str(start + self.page_size) if more else None,
            }
        if (match := re.fullmatch(r"blocks/([^/]+)", path)) and method == "DELETE":
            for blocks in self.children.values():
                blocks[:] = [block for block in blocks if block["id"] != match[1]]
            return 200, {"object": "block", "id": match[1], "archived": True}
        if (method, path) == ("POST", "databases"):
            database_id, source_id = self._new_id("database"), self._new_id("source")
            schema = body["initial_data_source"]["properties"]
            source = {
                "id": source_id,
                "properties": {name: {"type": next(iter(entry)), **entry} for name, entry in schema.items()},
            }
            self.databases[database_id] = {"object": "database", "id": database_id, "data_sources": [source]}
            return 200, self.databases[database_id]
        if match := re.fullmatch(r"databases/([^/]+)", path):
            database = self.databases.get(match[1])
            return (200, database) if database else missing
        if match := re.fullmatch(r"data_sources/([^/]+)(/query)?", path):
            sources = {source["id"]: source for base in self.databases.values() for source in base["data_sources"]}
            if match[1] not in sources:
                return missing
            if match[2]:
                return 200, {"object": "list", "results": self._query(match[1], body), "has_more": False}
            for name, entry in body.get("properties", {}).items():
                sources[match[1]]["properties"][name] = {"type": next(iter(entry)), **entry}
            return 200, sources[match[1]]
        raise AssertionError(f"No route for {method} {path}. Add it to FakeNotion._route.")

    def _query(self, source_id: str, body: dict[str, Any]) -> list[dict[str, Any]]:
        wanted = body["filter"]
        return [
            row
            for row in self.rows(source_id)
            if self.plain_text(row["properties"].get(wanted["property"])) == wanted["rich_text"]["equals"]
        ][: body.get("page_size", PAGE_SIZE)]

    def rows(self, source_id: str | None = None) -> list[dict[str, Any]]:
        """The rows of one database, or of all of them."""
        rows = [page for page in self.pages.values() if "data_source_id" in page["parent"]]
        return [row for row in rows if source_id in (None, row["parent"]["data_source_id"])]

    @classmethod
    def plain_text(cls, node: Any) -> str:
        """The text of any part of a request, as Notion shows it."""
        if isinstance(node, dict):
            if isinstance(node.get("content"), str):
                return node["content"]
            return "".join(cls.plain_text(item) for item in node.values())
        if isinstance(node, list):
            return "".join(cls.plain_text(item) for item in node)
        return ""

    def cells(self) -> list[str]:
        """The text of every title, text block and table cell of all pages and rows."""
        cells = []
        for page_id, page in self.pages.items():
            cells.extend(self.plain_text(value) for value in page.get("properties", {}).values())
            for block in self.children[page_id]:
                rows = block.get("table", {}).get("children")
                if rows:
                    cells.extend(self.plain_text(cell) for row in rows for cell in row["table_row"]["cells"])
                else:
                    cells.append(self.plain_text(block))
        return cells
