#!/usr/bin/env python3
"""
Create sample output files to demonstrate all formats

The samples come from the real tool, which runs over the fake API of the contract tests. No credential is needed.
"""

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).parent.parent))

from tests import contract_harness as harness

from cja_auto_sdr.core.json_io import write_text_atomic_compatible
from cja_auto_sdr.core.version import __version__


def _component(kind, short, name, description, **extra):
    """One metric or dimension as the API sends it, with the fields that a reader wants to see."""
    row = {"id": f"{kind}/{short}", "name": name, "title": name, "description": description}
    return {**row, "type": "int" if kind == "metrics" else "string", "schemaPath": f"web.{short}", **extra}


def sample_org():
    """The organization that the fake API serves: two data views that share some components."""
    page_type = [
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
    metrics = [
        _component("metrics", "pageviews", "Page Views", "Number of page views"),
        _component("metrics", "pageviews_app", "Page Views", None),
        _component("metrics", "revenue", "Revenue", "Total revenue", type="currency"),
    ]
    dimensions = [
        _component("dimensions", "page", "Page", "Name of the page"),
        _component("dimensions", "page_type", "Page Type", "", sourceFieldType="derived", fieldDefinition=page_type),
    ]
    changed = [metrics[0], {**metrics[2], "description": "Total revenue in USD"}]
    revenue_per_view = {
        "func": "divide",
        "col1": {"func": "metric", "name": "metrics/revenue"},
        "col2": {"func": "metric", "name": "metrics/pageviews"},
    }
    home_page = {"func": "contains", "val": {"func": "attr", "name": "dimensions/page"}, "str": "home"}
    return harness.FakeOrg(
        data_views=[
            {"id": "dv_12345", "name": "Web Production", "description": "Website", "owner": {"name": "Sample Owner"}},
            {"id": "dv_67890", "name": "Web Staging", "description": "Website", "owner": {"name": "Sample Owner"}},
        ],
        metrics={"dv_12345": metrics, "dv_67890": changed},
        dimensions={"dv_12345": dimensions, "dv_67890": dimensions},
        calculated_metrics=[harness.calculated_metric("cm_1", "Revenue per View", revenue_per_view, "dv_12345")],
        segments=[harness.segment("s_1", "Home Page Visits", home_page, "dv_12345")],
    )


def run_tool(folder, *argv):
    """Run the real tool over the fake API of the contract tests. Return the workspace and the result."""
    workspace = harness.Workspace.create(folder)
    result = harness.run_cli(argv, workspace, org=sample_org())
    if result.escaped or result.exit_code not in (0, 2):  # 2 is a policy result, e.g. a diff with changes.
        raise SystemExit(result.describe())
    return workspace, result


REPORTS = {
    "json": "sample_sdr.json",
    "html": "sample_sdr.html",
    "markdown": "sample_sdr.md",
    "excel": "sample_sdr.xlsx",
}
SAMPLES_DIR = Path("sample_outputs")


def create_report(output_format, name):
    """Create the SDR in one format with the real tool"""
    output_file = SAMPLES_DIR / output_format / name
    with tempfile.TemporaryDirectory() as folder:
        argv = ("dv_12345", "--format", output_format, "--include-all-inventory", "--output", name)
        workspace, _ = run_tool(Path(folder), *argv)
        output_file.write_bytes((workspace.root / name).read_bytes())
    print(f"   ✓ Created {output_file}")


def create_csv_reports():
    """Create the CSV files of the SDR with the real tool"""
    with tempfile.TemporaryDirectory() as folder:
        argv = ("dv_12345", "--format", "csv", "--include-all-inventory", "--output-dir", "out")
        workspace, _ = run_tool(Path(folder), *argv)
        for source in sorted((workspace.root / "out").glob("*_csv/*")):
            (SAMPLES_DIR / "csv" / source.name).write_bytes(source.read_bytes())
    print(f"   ✓ Created {SAMPLES_DIR / 'csv'}")


def agent_samples():
    """Return file name -> text of every JSON sample for agents, from real runs of the tool."""
    diff = ("--diff", "dv_12345", "dv_67890", "--changes-only", "--agent-mode", "--run-summary-json", "summary.json")
    commands = {
        "sample_list_dataviews_agent_mode.json": ("--list-dataviews", "--agent-mode"),
        "sample_org_report_with_advisories.json": ("--org-report", "--overlap-threshold", "0.5", "--agent-mode"),
        "sample_diff_with_advisories.json": diff,
        "sample_run_summary_with_advisories.json": diff,
    }
    samples = {}
    for name, argv in commands.items():
        with tempfile.TemporaryDirectory() as folder:
            workspace, result = run_tool(Path(folder).resolve(), *argv)
            text = result.stdout
            if "run_summary" in name:
                text = (workspace.root / "summary.json").read_text(encoding="utf-8")
                # The folder of this run says nothing to a reader.
                text = text.replace(str(workspace.root), "/work")
        samples[name] = text.rstrip("\n") + "\n"
    return samples


def create_agent_outputs():
    """Create the JSON samples for agents with the real tool"""
    output_dir = Path("sample_outputs/agent")
    for name, text in agent_samples().items():
        write_text_atomic_compatible(output_dir / name, text)
        print(f"   ✓ Created {output_dir / name}")


def main():
    print(f"Creating sample output files with version {__version__}")
    for output_format, name in REPORTS.items():
        create_report(output_format, name)
    create_csv_reports()
    create_agent_outputs()


if __name__ == "__main__":
    main()
