"""Make docs/showcase.gif, the slideshow in the README.

Every slide shows what the tool wrote for a made-up data view. The script starts the real
commands over the fake API of the contract tests, so it needs no credential. It needs
Google Chrome and FFmpeg on this computer.

Run: uv run python scripts/make_showcase.py
"""

from __future__ import annotations

import argparse
import html
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import openpyxl

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tests import contract_harness as harness

from cja_auto_sdr.core.json_io import dumps_json, parse_json
from cja_auto_sdr.output.writers import notion

ROOT = Path(__file__).resolve().parents[1]
TOOL = "cja_auto_sdr"
PRODUCT = "Solution design reference for Customer Journey Analytics"
OUTPUTS = ["Excel", "CSV", "JSON", "HTML", "Markdown", "Notion", "Apache Ossie"]
DATA_VIEW = "dv_12345"
WIDTH, HEIGHT = 1120, 720
WINDOW_WIDTH, WINDOW_HEIGHT, BAR_HEIGHT, OUTPUTS_HEIGHT = 752, 572, 36, 54
RED = "#ff5a4f"
MONO = '"SF Mono",Menlo,Consolas,monospace'
SANS = '-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif'
SERIF = 'Charter,"Iowan Old Style",Georgia,serif'

DIMENSIONS = {
    "User ID": "Hashed ID of a signed-in person",
    "Plan": "Subscription plan",
    "Campaign": "Tracking code of the last paid click",
    "Search Term": "Internal search keyword",
    "Login Status": "Signed in or guest",
    "Customer Type": "New or returning customer",
    "Form Name": "Name of the submitted form",
    "Video Name": "Title of the video",
    "Store ID": "Store chosen for pickup",
    "Promo Code": "Code used at checkout",
    "Language": "Language of the page",
    "Page Type": "Group of pages, from the URL",
    "Site Section": "First level of the site",
    "App Version": "Release of the mobile app",
    "Membership Tier": "Loyalty level",
}
METRICS = {
    "Orders": "Completed orders",
    "Revenue": "Order value",
    "Page Views": "Number of page views",
    "Cart Adds": "Items added to the cart",
    "Checkouts": "Checkout started",
    "Sign-ups": "New accounts",
    "Logins": "Successful sign-ins",
    "Searches": "Internal searches",
    "Video Starts": "Videos started",
    "Downloads": "Files downloaded",
    "Newsletter Sign-ups": None,  # the quality check finds this one
}
PAGE_TYPE = [
    {"func": "raw-field", "id": "web.page", "label": "page"},
    {
        "func": "match",
        "field": "page",
        "branches": [
            {"pred": {"func": "contains", "val": "home"}, "map-to": "Home"},
            {"pred": {"func": "starts-with", "val": "/p/"}, "map-to": "Product"},
        ],
        "default": "Other",
    },
]


@dataclass(frozen=True)
class Slide:
    """One picture of the slideshow."""

    step: str
    title: str  # two lines, split at "|"
    text: str
    note: str  # two lines, split at "|"
    window: str
    page: str
    dark: bool = False
    output: str = ""  # the entry of OUTPUTS that is selected
    seconds: float = 4.25


def _escape(text: str) -> str:
    return html.escape(text, quote=False)


def terminal(command: str, output: str) -> str:
    """A command and what it printed, in the largest font that fits the window."""
    lines = [*command.split("\n"), *output.splitlines()]
    height = WINDOW_HEIGHT - BAR_HEIGHT - 50
    size = min(19.0, (WINDOW_WIDTH - 54) / ((max(map(len, lines)) + 3) * 0.605), height / (1.42 * len(lines)))
    spacing = min(1.85, height / (size * len(lines)))
    marks = {"+": "add", "-": "remove", "~": "change"}
    rows = []
    for line in output.splitlines():
        row = _escape(line)
        if mark := re.match(r"\s*(\[?([+~-])\]?) (?=(?!out/)[a-z]+[/_])", line):
            row = row.replace(mark[1], f'<i class="{marks[mark[2]]}">{mark[1]}</i>', 1)
        elif line.startswith("SUCCESS"):
            row = f'<i class="add">{row}</i>'
        elif re.match(r"SDR DIFF|DRIFT SUMMARY|TRENDING |Top Drift|[A-Z]+ CHANGES", line):
            row = f"<b>{row}</b>"
        rows.append(row)
    style = f"""body{{margin:0;padding:18px 24px;background:#0d0d0d;color:#cfcec6;font:{size:.2f}px/{spacing:.3f} {MONO}}}
pre{{margin:0;font:inherit}} .command{{color:#fff;margin-bottom:8px}} i{{font-style:normal}} b{{color:#fff}}
.prompt{{color:{RED}}} .add{{color:#8fd19a}} .remove{{color:#e8877a}} .change{{color:#e5c07b}}"""
    prompt = f'<pre class="command"><i class="prompt">$</i> {_escape(command)}</pre>'
    return f"<style>{style}</style>{prompt}<pre>{chr(10).join(rows)}</pre>"


def section(report: str, name: str, columns: list[str], rows: int = 99) -> str:
    """A section of the HTML report with only the named columns and the first rows."""
    found = re.search(rf"<h2[^>]*>[^<\w]*{name}\b.*?</table>", report, re.DOTALL)
    if found is None:
        raise SystemExit(f"The HTML report has no section {name}.")
    keep: list[int] = []

    def shorten(row: re.Match[str]) -> str:
        nonlocal keep
        cells = re.findall(r"<t[hd]\b[^>]*>.*?</t[hd]>", row[2], re.DOTALL)
        if not keep:
            names = [re.sub(r"<[^>]+>", "", cell).strip() for cell in cells]
            keep = [names.index(column) for column in columns]
        return row[1] + "".join(cells[index] for index in keep) + "</tr>"

    body = re.sub(r"(<tr[^>]*>)(.*?)</tr>", shorten, found[0], flags=re.DOTALL)
    parts = body.split("</tr>")
    return body if len(parts) <= rows + 2 else "</tr>".join(parts[: rows + 1]) + "</tr></tbody></table>"


def report_page(report: str, body: str, zoom: float, extra_style: str = "") -> str:
    """Parts of the HTML report with the style of the report."""
    style = re.search(r"<style>.*?</style>", report, re.DOTALL)
    fit = f"""body{{margin:0;max-width:none;padding:18px 24px;background:#fff;zoom:{zoom}}}
h2{{margin:0 0 10px}} table{{margin-bottom:20px}} td.long{{max-width:none;white-space:normal}}{extra_style}"""
    return f"{style[0] if style else ''}<style>{fit}</style>{body}"


def workbook_page(path: Path, columns: list[str], rows: int = 15) -> str:
    """The first rows of the Dimensions sheet, drawn with the values and colors of the workbook."""
    sheet = openpyxl.load_workbook(path)["Dimensions"]
    chosen = [next(cell.column for cell in sheet[1] if cell.value == column) for column in columns]

    def draw(cell: Any) -> str:
        style = "font-weight:600;" if cell.font.b else ""
        if cell.fill.fill_type == "solid":
            style += f"background:#{cell.fill.fgColor.rgb[-6:]};"
        if cell.font.color is not None and isinstance(cell.font.color.rgb, str):
            style += f"color:#{cell.font.color.rgb[-6:]};"
        return f'<td style="{style}">{_escape(str(cell.value or ""))}</td>'

    head = "".join(f"<th>{openpyxl.utils.get_column_letter(column)}</th>" for column in chosen)
    body = "".join(
        f"<tr><th>{row}</th>{''.join(draw(sheet.cell(row, column)) for column in chosen)}</tr>"
        for row in range(1, rows + 1)
    )
    style = f"""body{{margin:14px;background:#fff;color:#111;font:15px/1 {SANS}}}
table{{border-collapse:collapse;width:100%}} td,th{{border:1px solid #d9d9d9;height:27px;padding:0 9px;text-align:left}}
th{{background:#f3f2f0;color:#55534e;font-weight:400;text-align:center}} tr>th:first-child{{width:34px}}"""
    return f"<style>{style}</style><table><tr><th></th>{head}</tr>{body}</table>"


def json_page(text: str, matches: Callable[[dict[str, Any]], bool]) -> str:
    """The first object in a JSON file that matches."""

    def search(node: Any) -> Iterator[dict[str, Any]]:
        if isinstance(node, dict):
            if matches(node):
                yield node
            node = list(node.values())
        if isinstance(node, list):
            for child in node:
                yield from search(child)

    lines = dumps_json(next(search(parse_json(text))), indent=2, ensure_ascii=False).splitlines()
    size, spacing = (19, 1.95) if len(lines) < 16 else (14.5, 1.5)
    lines = lines[: int((WINDOW_HEIGHT - OUTPUTS_HEIGHT - BAR_HEIGHT - 30) / (size * spacing))]
    colored = [re.sub(r'^(\s*)("[^"]*")(?=:)', r"\1<b>\2</b>", _escape(line)) for line in lines]
    style = f"""body{{margin:0;padding:16px 24px;background:#fff;color:#2b2a28}}
pre{{margin:0;font:{size}px/{spacing} {MONO}}} b{{font-weight:400;color:#b5121b}}"""
    return f"<style>{style}</style><pre>{chr(10).join(colored)}</pre>"


def notion_page(title: str, blocks: list[dict[str, Any]], columns: list[str], facts: int, rows: int) -> str:
    """The content that the tool sends to Notion. The layout is a preview, because no page is made."""

    def plain(parts: list[dict[str, Any]]) -> str:
        return "".join(part["text"]["content"] for part in parts)

    callout = plain(blocks[0]["callout"]["rich_text"]).split("\n")[:facts]
    index = next(
        index
        for index, block in enumerate(blocks)
        if block["type"] == "heading_2" and plain(block["heading_2"]["rich_text"]).endswith("Dimensions")
    )
    table = [[plain(cell) for cell in row["table_row"]["cells"]] for row in blocks[index + 1]["table"]["children"]]
    keep = [table[0].index(column) for column in columns]
    drawn = "".join(f"<tr>{''.join(f'<td>{_escape(row[place])}</td>' for place in keep)}</tr>" for row in table[:rows])
    style = f"""body{{margin:0;padding:20px 24px;background:#fff;color:#2f2e2b;font:15px/1.5 {SANS}}}
h1{{font-size:27px;line-height:1.2;margin:0 0 14px}} h2{{font-size:20px;margin:16px 0 8px}}
div{{background:#f3f2ef;border-radius:5px;padding:11px 16px}} table{{border-collapse:collapse;width:100%;font-size:13.6px}}
td{{border:1px solid #e3e1dc;padding:6px 8px;white-space:nowrap}} tr:first-child td{{background:#f7f6f3;font-weight:600}}"""
    heading = _escape(plain(blocks[index]["heading_2"]["rich_text"]))
    return (
        f"<style>{style}</style><h1>{_escape(title)}</h1><div>{'<br>'.join(map(_escape, callout))}</div>"
        f"<h2>{heading}</h2><table>{drawn}</table>"
    )


def slide_page(slide: Slide, steps: list[str]) -> str:
    """The whole picture: the text on the left, the window on the right, the steps below."""
    top, height, outputs = 82, WINDOW_HEIGHT, ""
    if slide.output:
        outputs = "".join(f'<b class="{"on" if name == slide.output else ""}">{name}</b>' for name in OUTPUTS)
        outputs = f'<div class="outputs">{outputs}</div>'
        top, height = top + OUTPUTS_HEIGHT, height - OUTPUTS_HEIGHT
    names = "".join(f'<b class="{"on" if step == slide.step else ""}">{step}</b>' for step in steps)
    dots = "".join(f'<i style="background:{color}"></i>' for color in ("#c89184", "#cbae79", "#8faa85"))
    bar = "background:#232321;color:#a3a29a" if slide.dark else "background:#efede4;color:#6d6c63"
    style = f"""*{{box-sizing:border-box}} body{{margin:0;background:#15171a;color:#f4f3f0;font-family:{SANS}}}
body>*{{position:absolute}} b{{font-weight:400}}
.brand{{left:36px;top:32px;font-size:18px;font-weight:650;display:flex;gap:11px;align-items:center}}
.brand i{{width:19px;height:19px;border-radius:5px;background:{RED}}}
.product{{right:32px;top:35px;font-size:14.5px;color:#a3a29a}} .story{{left:36px;top:150px;width:254px}}
.count{{color:{RED};font-size:15px;font-weight:650}}
h1{{font:500 39px/1.06 {SERIF};letter-spacing:-.02em;margin:14px 0 18px;white-space:nowrap}}
p{{margin:0;font-size:17.5px;line-height:1.5;color:#c9c8c0}}
.note{{border-top:1px solid #34343a;margin-top:24px;padding-top:16px;font-size:15px;line-height:1.6;color:#a3a29a}}
.outputs{{left:336px;top:82px;width:{WINDOW_WIDTH}px;display:flex;gap:8px}}
.outputs b{{font-size:15px;line-height:1;padding:11px 10.5px;border-radius:7px;border:1px solid #4a4a50;color:#e6e4dd;white-space:nowrap}}
.outputs .on{{background:#c8221d;border-color:#c8221d;color:#fff}}
.window{{left:336px;top:{top}px;width:{WINDOW_WIDTH}px;height:{height}px;border:1px solid #34343a;border-radius:12px;overflow:hidden}}
.bar{{height:{BAR_HEIGHT}px;display:flex;align-items:center;gap:7px;padding:0 16px;font:11.5px {MONO};{bar}}}
.bar i{{width:9px;height:9px;border-radius:50%}} .bar span{{margin-left:10px}}
iframe{{display:block;border:0;width:100%;height:{height - BAR_HEIGHT}px}}
.steps{{left:36px;bottom:24px;display:flex;gap:22px;font-size:15px;color:#a3a29a}}
.steps .on{{color:#fff;font-weight:650;box-shadow:0 5px 0 -2px {RED}}}
.source{{right:32px;bottom:24px;font-size:13.5px;color:#a3a29a}}"""
    return f"""<!doctype html><meta charset="utf-8"><style>{style}</style>
<div class="brand"><i></i>{TOOL}</div><div class="product">{PRODUCT}</div>
<div class="story"><div class="count">{steps.index(slide.step) + 1} of {len(steps)}</div>
<h1>{slide.title.replace("|", "<br>")}</h1><p>{slide.text}</p>
<div class="note">{slide.note.replace("|", "<br>")}</div></div>
{outputs}<div class="window"><div class="bar">{dots}<span>{_escape(slide.window)}</span></div>
<iframe scrolling="no" srcdoc="{html.escape('<!doctype html><meta charset="utf-8">' + slide.page)}"></iframe></div>
<div class="steps">{names}</div><div class="source">Real output, sample data</div>"""


def _component(kind: str, name: str, description: str | None) -> dict[str, Any]:
    """One metric or dimension as the API sends it."""
    short = re.sub(r"\W", "_", name.lower())
    row = {"id": f"{kind}/{short}", "name": name, "title": name, "description": description}
    row |= {"type": "int" if kind == "metrics" else "string", "schemaPath": f"web.{short}"}
    if name == "Revenue":
        row["type"] = "currency"
    if name == "Page Type":
        row |= {"sourceFieldType": "derived", "fieldDefinition": PAGE_TYPE}
    return row


def _components(kind: str, *names: str) -> list[dict[str, Any]]:
    known = DIMENSIONS if kind == "dimensions" else METRICS
    return [_component(kind, name, known.get(name, name)) for name in names]


def _data_view(view_id: str, name: str) -> dict[str, Any]:
    return {"id": view_id, "name": name, "description": name, "owner": {"name": "Sample Owner"}}


def one_data_view(*, newest: bool) -> harness.FakeOrg:
    """The data view of most slides. The older state is the first snapshot of the Compare slide."""
    dimensions = _components("dimensions", *DIMENSIONS)
    metrics = _components("metrics", *METRICS)
    if not newest:
        dimensions.pop()
        dimensions[2] |= {"name": "Campaign (old)", "title": "Campaign (old)"}
        metrics[-1] = _component("metrics", "Checkout v2", "Test of the new checkout")

    def ratio(top: str, bottom: str) -> dict[str, Any]:
        columns = {f"col{n}": {"func": "metric", "name": f"metrics/{m}"} for n, m in ((1, top), (2, bottom))}
        return {"func": "divide", **columns}

    def test(func: str, dimension: str, value: str) -> dict[str, Any]:
        return {"func": func, "val": {"func": "attr", "name": f"dimensions/{dimension}"}, "str": value}

    return harness.FakeOrg(
        data_views=[_data_view(DATA_VIEW, "Web Production")],
        metrics={DATA_VIEW: metrics},
        dimensions={DATA_VIEW: dimensions},
        calculated_metrics=[
            harness.calculated_metric("cm_1", "Average Order Value", ratio("revenue", "orders"), DATA_VIEW),
            harness.calculated_metric("cm_2", "Cart to Order Rate", ratio("orders", "cart_adds"), DATA_VIEW),
        ],
        segments=[
            harness.segment("s_1", "Campaign Traffic", test("streq", "campaign", "paid"), DATA_VIEW),
            harness.segment("s_2", "Checkout Pages", test("contains", "site_section", "checkout"), DATA_VIEW),
        ],
    )


def organization(week: int) -> harness.FakeOrg:
    """All data views of the sample organization in one of four weeks. Each week some of them change."""
    names, counts = list(DIMENSIONS), list(METRICS)
    more = min(week, 2)
    screens = ["Screen Name", "Push Message", "Device Model", "OS Version"][: 2 if week < 2 else 4]
    views = [
        (DATA_VIEW, "Web Production", names[: 13 + more], counts[: 9 + more]),
        ("dv_67890", "Web Staging", names[:13], counts[:9]),
        ("dv_24680", "Mobile App", names[:6] + screens, [*counts[:4], "App Opens", "Push Opens"]),
    ]
    if week >= 2:
        kiosk = ["Kiosk ID", "Kiosk City", "Receipt Type"][: 1 if week == 2 else 3]
        views.append(("dv_13579", "Store Kiosk", names[:5] + kiosk, [*counts[:3], "Kiosk Scans"]))
    return harness.FakeOrg(
        data_views=[_data_view(view_id, name) for view_id, name, _, _ in views],
        metrics={view_id: _components("metrics", *metrics) for view_id, _, _, metrics in views},
        dimensions={view_id: _components("dimensions", *dimensions) for view_id, _, dimensions, _ in views},
        calculated_metrics=[],
        segments=[],
    )


def run(workspace: harness.Workspace, command: str, org: harness.FakeOrg, **options: Any) -> str:
    """Start the tool with the command that a slide shows. Return what it printed."""
    result = harness.run_cli(shlex.split(command.replace("\\\n", " "))[1:], workspace, org=org, **options)
    if result.escaped or result.exit_code not in (0, 2):  # 2 is a policy result, e.g. a diff with changes.
        raise SystemExit(result.describe())
    return result.stdout


def notion_content(workspace: harness.Workspace, command: str) -> dict[str, Any]:
    """The title and the blocks that the tool sends to Notion. Nothing is sent."""
    sent: dict[str, Any] = {}

    def keep(_client: Any, _parent: str, title: str, _data_view: str, blocks: Any, *_rest: Any, **_options: Any) -> str:
        sent.update(title=title, blocks=blocks)
        return "0" * 32

    run(
        workspace,
        command,
        one_data_view(newest=True),
        env={"NOTION_TOKEN": "sample", "NOTION_PARENT_PAGE_ID": "0" * 32},
        patches=[
            lambda: patch.object(notion, "_require_notion_client", lambda: MagicMock),
            lambda: patch.object(notion, "create_or_update_page", keep),
        ],
    )
    return sent


def weekly_drift(workspace: harness.Workspace, command: str) -> str:
    """Run the organization report once for each week. The three earlier runs get a date in an earlier week."""
    today = datetime.now(UTC)
    printed = ""
    for week in range(4):
        known = set(workspace.root.parent.rglob("org_report_snapshots/**/*.json"))
        printed = run(workspace, command, organization(week))
        for path in set(workspace.root.parent.rglob("org_report_snapshots/**/*.json")) - known:
            earlier = today - timedelta(weeks=3 - week)
            text = path.read_text(encoding="utf-8")
            for now in {f"{today:%Y-%m-%d}", f"{today.astimezone():%Y-%m-%d}"}:
                text = text.replace(now, f"{earlier:%Y-%m-%d}")
            path.write_text(text, encoding="utf-8")
    return printed


def make_slides(folder: Path) -> list[Slide]:
    """Start the tool on the sample data and put its output on the slides."""
    workspace = harness.Workspace.create(folder / "tool")
    newest = one_data_view(newest=True)
    inventory = f"{TOOL} {DATA_VIEW} --include-all-inventory --output-dir out"
    generate = f"{TOOL} {DATA_VIEW} --format all \\\n    --include-all-inventory --output-dir out"
    compare = f"{TOOL} --compare-snapshots before.json after.json --changes-only"
    drift = f"{TOOL} --org-report --trending-window 4"

    run(workspace, f"{TOOL} {DATA_VIEW} --snapshot before.json", one_data_view(newest=False))
    run(workspace, f"{TOOL} {DATA_VIEW} --snapshot after.json", newest)
    generated = run(workspace, generate, newest)
    generated = generated[generated.index("SUCCESS") :]
    generated = "\n".join(line for line in generated.splitlines() if "Total runtime" not in line)
    run(workspace, f"{inventory} --format ossie", newest)
    page = notion_content(workspace, f"{inventory} --format notion")
    compared = run(workspace, compare, newest)
    compared = re.sub(r"\n=+(?=\n|$)", "", compared[compared.index("METRICS CHANGES") :])
    trend = weekly_drift(workspace, drift)
    trend = trend[trend.index("TRENDING (") :]
    counts, movers = trend.split("Period Deltas:")[0], trend[trend.index("Top Drift:") :].split("\n\n")[0]
    trend = re.sub(r"\n═+", "", f"{counts.rstrip()}\n\n{movers}")

    base = f"CJA_DataView_Web Production_{DATA_VIEW}_SDR"
    files = workspace.root / "out"
    report = (files / f"{base}.html").read_text(encoding="utf-8")
    components = section(report, "Dimensions", ["id", "name", "description", "schemaPath"], rows=11)
    logic = section(report, "Derived Fields", ["name", "id", "logic_summary"])
    logic += section(report, "Calculated Metrics", ["name", "id", "formula_summary"])
    logic += section(report, "Segments", ["name", "id", "definition_summary"])
    quality = section(report, "Data Quality", ["Severity", "Category", "Item Name", "Issue", "Rule ID"])
    quality += section(report, "Coverage", ["Family", "State", "Count"])
    style = "table{margin:0 0 20px;box-shadow:none} h2{font-size:21px}"
    formats = (
        "Get the format|you need.",
        "Excel for review, JSON for scripts, Notion for your team and Ossie for AI agents.",
        "One run can write Excel, CSV,|JSON, HTML and Markdown",
    )
    pages = {
        "Excel": (f"{base}.xlsx · Dimensions", workbook_page(files / f"{base}.xlsx", ["name", "id", "description"])),
        "JSON": (
            f"{base}.json · excerpt",
            json_page(
                (files / f"{base}.json").read_text(encoding="utf-8"),
                lambda row: row.get("id") == "dimensions/campaign",
            ),
        ),
        "Notion": (
            "Notion page · excerpt, preview layout",
            notion_page(page["title"], page["blocks"], ["id", "name", "description", "schemaPath"], facts=2, rows=8),
        ),
        "Apache Ossie": (
            f"{base}.ossie.json · excerpt",
            json_page(
                (files / f"{base}.ossie.json").read_text(encoding="utf-8"),
                lambda row: row.get("name") == "campaign" and "expression" in row,
            ),
        ),
    }
    return [
        Slide(
            "Generate",
            "Document a|data view.",
            "One command reads the setup and writes the solution design reference (SDR).",
            "Customer Journey Analytics API|Read-only",
            "Terminal · excerpt",
            terminal(generate, generated.strip()),
            dark=True,
        ),
        Slide(
            "Review",
            "See every|component.",
            "Dimensions and metrics, each with its ID, name, description and schema path.",
            "Also segments, calculated|metrics and derived fields",
            f"{base}.html · excerpt",
            report_page(report, components, 0.97, style),
        ),
        *(Slide("Extract", *formats, *view, output=name, seconds=2.5) for name, view in pages.items()),
        Slide(
            "Logic",
            "Read the logic|as text.",
            "Formulas and rules are written out, so you do not have to read the JSON definition.",
            "Derived fields, calculated|metrics and segments",
            f"{base}.html · excerpt",
            report_page(report, logic, 0.97, style + " td{padding:9px 12px}"),
        ),
        Slide(
            "Quality",
            "Find what|to fix.",
            "Each issue has a severity and a rule ID, so you know what to fix first.",
            "Can fail a CI job at the|severity you choose",
            f"{base}.html · excerpt",
            report_page(report, quality, 0.93, style),
        ),
        Slide(
            "Compare",
            "See what|changed.",
            "Compare two snapshots. Components are matched by ID, so a new name shows as a change.",
            "Reads saved snapshots|No API calls",
            "Terminal · excerpt",
            terminal(compare, compared.strip()),
            dark=True,
        ),
        Slide(
            "Drift",
            "Track changes|over time.",
            "See how the counts moved and which data views changed most.",
            "All data views|of the organization",
            "Terminal · excerpt",
            terminal(drift, trend.strip()),
            dark=True,
        ),
    ]


def find_chrome() -> str:
    """Google Chrome or Chromium on this computer."""
    mac = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
    names = ("google-chrome", "chromium", "chrome", mac)
    chrome = next((path for name in names if (path := shutil.which(name))), None)
    if chrome is None:
        raise SystemExit("Google Chrome was not found. Install it and run this script again.")
    return chrome


def take_picture(chrome: str, folder: Path, number: int, page: str) -> Path:
    """Open the page in Chrome without a window and save a picture of it."""
    source, picture = folder / f"slide{number}.html", folder / f"slide{number}.png"
    source.write_text(page, encoding="utf-8")
    command = [
        chrome,
        "--headless=new",
        "--disable-gpu",
        "--no-first-run",
        "--hide-scrollbars",
        "--virtual-time-budget=3000",
        f"--user-data-dir={folder / f'profile{number}'}",
        f"--window-size={WIDTH},{HEIGHT}",
        f"--screenshot={picture}",
        source.as_uri(),
    ]
    for _attempt in range(3):  # Chrome sometimes ends without a picture when many start at once.
        subprocess.run(command, capture_output=True, check=False, timeout=60)
        if picture.exists():
            return picture
    raise SystemExit(f"Chrome made no picture of {source}.")


def write_gif(slides: list[Slide], target: Path, folder: Path) -> None:
    """Draw every slide and join the pictures, with a line at the bottom that shows the progress."""
    steps = list(dict.fromkeys(slide.step for slide in slides))
    chrome = find_chrome()
    with ThreadPoolExecutor(4) as pool:
        pages = [slide_page(slide, steps) for slide in slides]
        pictures = list(pool.map(lambda item: take_picture(chrome, folder, *item), enumerate(pages)))
    entries = [f"file '{path}'\nduration {slide.seconds}\n" for path, slide in zip(pictures, slides, strict=True)]
    playlist = folder / "slides.txt"
    playlist.write_text("".join(entries) + f"file '{pictures[-1]}'\n", encoding="utf-8")
    total = sum(slide.seconds for slide in slides)
    filters = (
        f"[0:v]fps=8,format=rgb24[video];color=c=0x{RED[1:]}:s={WIDTH}x3:r=8[line];"
        f"[video][line]overlay=x='-{WIDTH}+{WIDTH}*t/{total}':y={HEIGHT - 3}:shortest=1,split[a][b];"
        "[a]palettegen=stats_mode=full[palette];[b][palette]paletteuse=dither=none:diff_mode=rectangle"
    )
    command = ["ffmpeg", "-loglevel", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(playlist)]
    subprocess.run([*command, "-filter_complex", filters, "-t", str(total), "-loop", "0", str(target)], check=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="Make the slideshow in the README.")
    parser.add_argument("--out", type=Path, default=ROOT / "docs" / "showcase.gif", help="the GIF file to write")
    target = parser.parse_args().out.resolve()
    if shutil.which("ffmpeg") is None:
        raise SystemExit("FFmpeg was not found. Install it and run this script again.")
    with tempfile.TemporaryDirectory() as folder:
        write_gif(make_slides(Path(folder).resolve()), target, Path(folder).resolve())


if __name__ == "__main__":
    main()
