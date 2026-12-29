"""Publish an SDR workbook only after every sheet and workbook close succeeds."""

from __future__ import annotations

import os
import shutil
import stat
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from pathlib import Path

import pandas as pd
from xlsxwriter.exceptions import FileCreateError
from xlsxwriter.worksheet import Worksheet

from cja_auto_sdr.core.exceptions import OutputError
from cja_auto_sdr.core.json_io import name_the_target

_EXCEL_MAX_CELL_UNITS = 32767
"""The longest text that a cell can hold, in UTF-16 code units."""


class _MarkingWorksheet(Worksheet):  # type: ignore[misc]  # xlsxwriter ships no types
    """A worksheet that ends a text with "…" when the text is too long for a cell.

    xlsxwriter cuts such a text without a sign, and a reader would take it as complete.
    """

    def _write_string(self, row: int, col: int, string: str, cell_format: object = None) -> int:
        # A character has one or two units, so a text of at most half the limit always fits.
        if len(string) > _EXCEL_MAX_CELL_UNITS // 2:
            units = string.encode("utf-16-le", "surrogatepass")
            if len(units) > 2 * _EXCEL_MAX_CELL_UNITS:
                # "ignore" drops the first half of a pair when the cut goes through a character.
                string = units[: 2 * (_EXCEL_MAX_CELL_UNITS - 1)].decode("utf-16-le", "ignore") + "…"
        result: int = super()._write_string(row, col, string, cell_format)
        return result


def prepare_staged_destination(destination: str | Path, *, label: str = "Excel") -> tuple[Path, int | None]:
    """Resolve *destination* and validate it for replace-based publishing.

    Returns the resolved real path and the previous permission bits (None when
    the destination does not exist yet). Hardlinked and non-regular
    destinations cannot preserve their inode semantics with replacement, so
    they raise ``OutputError`` before anything is rendered.
    """
    target = Path(destination).resolve()
    try:
        previous = target.stat()
    except FileNotFoundError:
        return target, None
    if not stat.S_ISREG(previous.st_mode):
        raise OutputError(f"{label} destination is not a regular file: {destination}. Choose a regular file path.")
    if previous.st_nlink > 1:
        raise OutputError(f"{label} destination has multiple hard links: {destination}. Choose an unlinked file path.")
    return target, stat.S_IMODE(previous.st_mode)


@contextmanager
def staged_excel_writer(destination: str | Path) -> Iterator[pd.ExcelWriter]:  # noqa: TID251 - this is the helper
    """Stage beside the resolved target, retaining symlinks and ordinary file modes.

    New workbooks are created normally inside a short sibling directory,
    allowing the OS to apply umask.
    """
    target, previous_mode = prepare_staged_destination(destination)

    # Match the other SDR writers, which create a missing output directory.
    target.parent.mkdir(parents=True, exist_ok=True)
    staging_dir = Path(tempfile.mkdtemp(prefix=".xlsx-", dir=target.parent))
    staged = staging_dir / "workbook.xlsx"
    try:
        # cja-rule: allow CJA002 this is a shared writer, in a staging folder
        workbook_file = staged.open("wb")
        try:
            # Cell text from the API is data, never a formula (e.g. a name like "=Revenue") and never a
            # hyperlink (xlsxwriter would rewrite "mailto:a@b" and drop URLs over 2079 characters).
            writer = pd.ExcelWriter(  # noqa: TID251 - this is the helper
                workbook_file,
                engine="xlsxwriter",
                engine_kwargs={"options": {"strings_to_formulas": False, "strings_to_urls": False}},
            )
            writer.book.worksheet_class = _MarkingWorksheet
            try:
                yield writer
            except BaseException:
                with suppress(Exception):
                    writer.close()
                raise
            else:
                writer.close()
        except BaseException:
            with suppress(Exception):
                workbook_file.close()
            raise
        else:
            workbook_file.close()
        if previous_mode is not None:
            # cja-rule: allow CJA002 this is a shared writer, in a staging folder
            staged.chmod(previous_mode)
        os.replace(staged, target)  # noqa: TID251 - this is the Excel helper
    except FileCreateError as exc:
        # xlsxwriter wraps the OSError of a failed write. Give the caller the real error.
        cause = exc.args[0] if exc.args else None
        if not isinstance(cause, OSError):
            raise
        name_the_target(cause, destination)
        raise cause from None
    except OSError as exc:
        name_the_target(exc, destination)
        raise
    finally:
        shutil.rmtree(staging_dir, ignore_errors=True)
