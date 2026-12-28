"""Output writer registry (maps format names to the writer functions)."""

from __future__ import annotations

from collections.abc import Callable

from cja_auto_sdr.output.ossie import write_ossie_output
from cja_auto_sdr.output.writers import (
    write_csv_output,
    write_excel_output,
    write_html_output,
    write_json_output,
    write_markdown_output,
)
from cja_auto_sdr.output.writers.notion import write_notion_output

# The Ossie writer returns a list, because it writes two files. The others return one path.
WRITER_REGISTRY: dict[str, Callable[..., str | list[str]]] = {
    "csv": write_csv_output,
    "excel": write_excel_output,
    "xlsx": write_excel_output,
    "html": write_html_output,
    "json": write_json_output,
    "markdown": write_markdown_output,
    "md": write_markdown_output,
    "notion": write_notion_output,
    "ossie": write_ossie_output,
}


def get_writer(format_name: str) -> Callable[..., str | list[str]] | None:
    """Return a writer function for the given format name."""
    return WRITER_REGISTRY.get(format_name)


__all__ = ["WRITER_REGISTRY", "get_writer"]
