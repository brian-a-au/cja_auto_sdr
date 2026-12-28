"""Tests for apply_excel_formatting function"""

import logging
import os
import sys
from unittest.mock import Mock, patch

import numpy as np
import pandas as pd
import pytest

# Add parent directory to path for imports
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from cja_auto_sdr.generator import apply_excel_formatting


@pytest.fixture
def mock_logger():
    """Create a mock logger"""
    logger = Mock(spec=logging.Logger)
    logger.info = Mock()
    logger.debug = Mock()
    logger.warning = Mock()
    logger.error = Mock()
    return logger


@pytest.fixture
def sample_metrics_df():
    """Sample metrics DataFrame"""
    return pd.DataFrame(
        [
            {"name": "Metric 1", "type": "calculated", "id": "m1", "title": "Title 1", "description": "Desc 1"},
            {"name": "Metric 2", "type": "standard", "id": "m2", "title": "Title 2", "description": "Desc 2"},
            {"name": "Metric 3", "type": "calculated", "id": "m3", "title": "Title 3", "description": "Desc 3"},
        ],
    )


@pytest.fixture
def sample_dimensions_df():
    """Sample dimensions DataFrame"""
    return pd.DataFrame(
        [
            {"name": "Dimension 1", "type": "string", "id": "d1", "title": "Title 1", "description": "Desc 1"},
            {"name": "Dimension 2", "type": "string", "id": "d2", "title": "Title 2", "description": "Desc 2"},
        ],
    )


@pytest.fixture
def sample_data_quality_df():
    """Sample data quality DataFrame"""
    return pd.DataFrame(
        [
            {
                "Severity": "CRITICAL",
                "Category": "Missing Data",
                "Type": "Metrics",
                "Item Name": "Test",
                "Issue": "Missing desc",
                "Details": "No description",
            },
            {
                "Severity": "HIGH",
                "Category": "Duplicates",
                "Type": "Dimensions",
                "Item Name": "Test2",
                "Issue": "Duplicate name",
                "Details": "Found 2 times",
            },
            {
                "Severity": "MEDIUM",
                "Category": "Validation",
                "Type": "Metrics",
                "Item Name": "Test3",
                "Issue": "Invalid ID",
                "Details": "Bad format",
            },
            {
                "Severity": "LOW",
                "Category": "Info",
                "Type": "Dimensions",
                "Item Name": "Test4",
                "Issue": "Minor issue",
                "Details": "Details here",
            },
        ],
    )


@pytest.fixture
def sample_metadata_df():
    """Sample metadata DataFrame"""
    return pd.DataFrame(
        {"Property": ["Generated At", "Data View ID", "Total Metrics"], "Value": ["2024-01-01", "dv_test", "100"]},
    )


class _RecordingWorkbook:
    def __init__(self):
        self.add_format_calls = []

    def add_format(self, properties):
        self.add_format_calls.append(dict(properties))
        return {"properties": dict(properties), "call_index": len(self.add_format_calls)}


class TestExcelFormatCache:
    def test_reuses_identical_properties_even_when_key_order_differs(self):
        from cja_auto_sdr.output.sdr import ExcelFormatCache

        workbook = _RecordingWorkbook()
        cache = ExcelFormatCache(workbook)

        first = cache.get_format({"bold": True, "bg_color": "#366092"})
        second = cache.get_format({"bg_color": "#366092", "bold": True})

        assert first is second
        assert len(workbook.add_format_calls) == 1

    def test_uses_repr_for_nested_values_to_avoid_cache_key_collisions(self):
        from cja_auto_sdr.output.sdr import ExcelFormatCache

        workbook = _RecordingWorkbook()
        cache = ExcelFormatCache(workbook)

        list_format = cache.get_format({"levels": [1, 2]})
        string_format = cache.get_format({"levels": "[1, 2]"})

        assert list_format is not string_format
        assert len(workbook.add_format_calls) == 2


class TestApplyExcelFormattingIntegration:
    """Integration tests using real Excel files"""

    def test_formats_metrics_sheet(self, mock_logger, sample_metrics_df, tmp_path):
        """Test formatting of Metrics sheet with real Excel writer"""
        output_file = tmp_path / "test_output.xlsx"

        with pd.ExcelWriter(str(output_file), engine="xlsxwriter") as writer:
            apply_excel_formatting(writer, sample_metrics_df, "Metrics", mock_logger)

        # Verify file was created
        assert output_file.exists()

        # Verify logging
        mock_logger.info.assert_called()

    def test_formats_dimensions_sheet(self, mock_logger, sample_dimensions_df, tmp_path):
        """Test formatting of Dimensions sheet"""
        output_file = tmp_path / "test_output.xlsx"

        with pd.ExcelWriter(str(output_file), engine="xlsxwriter") as writer:
            apply_excel_formatting(writer, sample_dimensions_df, "Dimensions", mock_logger)

        assert output_file.exists()

    def test_formats_data_quality_sheet(self, mock_logger, sample_data_quality_df, tmp_path):
        """Test formatting of Data Quality sheet with severity colors"""
        output_file = tmp_path / "test_output.xlsx"

        with pd.ExcelWriter(str(output_file), engine="xlsxwriter") as writer:
            apply_excel_formatting(writer, sample_data_quality_df, "Data Quality", mock_logger)

        assert output_file.exists()

    def test_formats_metadata_sheet(self, mock_logger, sample_metadata_df, tmp_path):
        """Test formatting of Metadata sheet"""
        output_file = tmp_path / "test_output.xlsx"

        with pd.ExcelWriter(str(output_file), engine="xlsxwriter") as writer:
            apply_excel_formatting(writer, sample_metadata_df, "Metadata", mock_logger)

        assert output_file.exists()

    def test_formats_empty_dataframe(self, mock_logger, tmp_path):
        """Test formatting with empty DataFrame"""
        output_file = tmp_path / "test_output.xlsx"
        empty_df = pd.DataFrame(columns=["A", "B", "C"])

        with pd.ExcelWriter(str(output_file), engine="xlsxwriter") as writer:
            apply_excel_formatting(writer, empty_df, "Empty", mock_logger)

        assert output_file.exists()

    def test_formats_single_row_dataframe(self, mock_logger, tmp_path):
        """Test formatting with single row DataFrame"""
        output_file = tmp_path / "test_output.xlsx"
        single_row_df = pd.DataFrame([{"A": 1, "B": 2, "C": 3}])

        with pd.ExcelWriter(str(output_file), engine="xlsxwriter") as writer:
            apply_excel_formatting(writer, single_row_df, "Single", mock_logger)

        assert output_file.exists()

    def test_formats_long_text_values(self, mock_logger, tmp_path):
        """Test formatting with long text values"""
        output_file = tmp_path / "test_output.xlsx"
        long_text_df = pd.DataFrame([{"name": "A" * 200, "description": "B" * 500}])

        with pd.ExcelWriter(str(output_file), engine="xlsxwriter") as writer:
            apply_excel_formatting(writer, long_text_df, "LongText", mock_logger)

        assert output_file.exists()

    def test_formats_multiline_text_values(self, mock_logger, tmp_path):
        """Test formatting with multiline text values"""
        output_file = tmp_path / "test_output.xlsx"
        multiline_df = pd.DataFrame([{"name": "Line1\nLine2\nLine3", "description": "Desc\nwith\nmultiple\nlines"}])

        with pd.ExcelWriter(str(output_file), engine="xlsxwriter") as writer:
            apply_excel_formatting(writer, multiline_df, "Multiline", mock_logger)

        assert output_file.exists()

    def test_formats_special_characters(self, mock_logger, tmp_path):
        """Test formatting with special characters"""
        output_file = tmp_path / "test_output.xlsx"
        special_df = pd.DataFrame([{"name": "Test <>&\"'", "description": "Special: @#$%^&*()"}])

        with pd.ExcelWriter(str(output_file), engine="xlsxwriter") as writer:
            apply_excel_formatting(writer, special_df, "Special", mock_logger)

        assert output_file.exists()

    def test_formats_unicode_characters(self, mock_logger, tmp_path):
        """Test formatting with Unicode characters"""
        output_file = tmp_path / "test_output.xlsx"
        unicode_df = pd.DataFrame(
            [{"name": "Test \u00e9\u00e8\u00ea\u00eb", "description": "\u4e2d\u6587\u6d4b\u8bd5"}],
        )

        with pd.ExcelWriter(str(output_file), engine="xlsxwriter") as writer:
            apply_excel_formatting(writer, unicode_df, "Unicode", mock_logger)

        assert output_file.exists()


class TestApplyExcelFormattingMetricsSheet:
    """Tests specific to Metrics sheet formatting"""

    def test_reorders_columns_name_first(self, mock_logger, tmp_path):
        """Test that columns are reordered with name first for Metrics sheet"""
        output_file = tmp_path / "test_output.xlsx"

        # DataFrame with columns not in preferred order
        df = pd.DataFrame(
            [{"id": "m1", "type": "calculated", "name": "Metric 1", "title": "Title 1", "description": "Desc 1"}],
        )

        with pd.ExcelWriter(str(output_file), engine="xlsxwriter") as writer:
            apply_excel_formatting(writer, df, "Metrics", mock_logger)

        # Verify file was created successfully (formatting applied)
        assert output_file.exists()
        assert output_file.stat().st_size > 0

    def test_applies_alternating_row_colors(self, mock_logger, tmp_path, sample_metrics_df):
        """Test that alternating row colors are applied"""
        output_file = tmp_path / "test_output.xlsx"

        with pd.ExcelWriter(str(output_file), engine="xlsxwriter") as writer:
            apply_excel_formatting(writer, sample_metrics_df, "Metrics", mock_logger)

        # File should be created successfully with formatting
        assert output_file.exists()
        assert output_file.stat().st_size > 0


class TestApplyExcelFormattingDimensionsSheet:
    """Tests specific to Dimensions sheet formatting"""

    def test_reorders_columns_name_first(self, mock_logger, tmp_path):
        """Test that columns are reordered with name first for Dimensions sheet"""
        output_file = tmp_path / "test_output.xlsx"

        df = pd.DataFrame(
            [{"id": "d1", "type": "string", "name": "Dimension 1", "title": "Title 1", "description": "Desc 1"}],
        )

        with pd.ExcelWriter(str(output_file), engine="xlsxwriter") as writer:
            apply_excel_formatting(writer, df, "Dimensions", mock_logger)

        # Verify file was created successfully (formatting applied)
        assert output_file.exists()
        assert output_file.stat().st_size > 0


class TestApplyExcelFormattingDataQualitySheet:
    """Tests specific to Data Quality sheet formatting"""

    def test_adds_summary_section(self, mock_logger, tmp_path, sample_data_quality_df):
        """Test that summary section is added at top"""
        output_file = tmp_path / "test_output.xlsx"

        with pd.ExcelWriter(str(output_file), engine="xlsxwriter") as writer:
            apply_excel_formatting(writer, sample_data_quality_df, "Data Quality", mock_logger)

        # Verify file was created successfully with formatting
        assert output_file.exists()
        # File should be larger than a minimal Excel file due to summary/formatting
        assert output_file.stat().st_size > 1000

    def test_handles_all_severity_levels(self, mock_logger, tmp_path):
        """Test that all severity levels are handled"""
        output_file = tmp_path / "test_output.xlsx"

        df = pd.DataFrame(
            [
                {
                    "Severity": "CRITICAL",
                    "Category": "Test",
                    "Type": "Metrics",
                    "Item Name": "T1",
                    "Issue": "I1",
                    "Details": "D1",
                },
                {
                    "Severity": "HIGH",
                    "Category": "Test",
                    "Type": "Metrics",
                    "Item Name": "T2",
                    "Issue": "I2",
                    "Details": "D2",
                },
                {
                    "Severity": "MEDIUM",
                    "Category": "Test",
                    "Type": "Metrics",
                    "Item Name": "T3",
                    "Issue": "I3",
                    "Details": "D3",
                },
                {
                    "Severity": "LOW",
                    "Category": "Test",
                    "Type": "Metrics",
                    "Item Name": "T4",
                    "Issue": "I4",
                    "Details": "D4",
                },
                {
                    "Severity": "INFO",
                    "Category": "Test",
                    "Type": "Metrics",
                    "Item Name": "T5",
                    "Issue": "I5",
                    "Details": "D5",
                },
            ],
        )

        with pd.ExcelWriter(str(output_file), engine="xlsxwriter") as writer:
            apply_excel_formatting(writer, df, "Data Quality", mock_logger)

        assert output_file.exists()

    def test_handles_partial_severity_levels(self, mock_logger, tmp_path):
        """Test that partial severity levels are handled"""
        output_file = tmp_path / "test_output.xlsx"

        df = pd.DataFrame(
            [
                {
                    "Severity": "HIGH",
                    "Category": "Test",
                    "Type": "Metrics",
                    "Item Name": "T1",
                    "Issue": "I1",
                    "Details": "D1",
                },
            ],
        )

        with pd.ExcelWriter(str(output_file), engine="xlsxwriter") as writer:
            apply_excel_formatting(writer, df, "Data Quality", mock_logger)

        assert output_file.exists()


class TestDataQualityComponentIdsLimit:
    """Excel holds at most 32,767 characters in a cell."""

    @staticmethod
    def _write(tmp_path, logger, component_ids) -> str:
        import openpyxl

        output_file = tmp_path / "dq.xlsx"
        df = pd.DataFrame([{"Severity": "LOW", "Rule ID": "r1", "Component IDs": component_ids}])
        with pd.ExcelWriter(str(output_file), engine="xlsxwriter") as writer:
            apply_excel_formatting(writer, df, "Data Quality", logger)
        rows = list(openpyxl.load_workbook(output_file)["Data Quality"].iter_rows(values_only=True))
        assert rows[7][:3] == ("Severity", "Rule ID", "Component IDs")
        return rows[8][2]

    @pytest.mark.filterwarnings("error")
    def test_cuts_at_a_whole_id_and_says_how_many_are_left_out(self, tmp_path, mock_logger):
        import re

        ids = [f"metrics/some_long_metric_name_number_{i:05d}" for i in range(1500)]

        cell = self._write(tmp_path, mock_logger, ids)

        listed, note, left_out = re.fullmatch(r"(.*), (… \(\+(\d+) more; see the JSON output\))", cell).groups()
        kept = listed.split(", ")
        assert kept == ids[: len(kept)]
        assert len(kept) + int(left_out) == 1500
        assert len(cell) <= 32767
        # One more ID would not have fitted.
        assert len(", ".join(ids[: len(kept) + 1])) + len(", ") + len(note) > 32767

    @pytest.mark.filterwarnings("error")
    @pytest.mark.parametrize("last_length", [0, 1])
    def test_a_list_up_to_the_limit_is_not_changed(self, tmp_path, mock_logger, last_length):
        ids = ["a" * 16000, "b" * (16763 + last_length)]  # with the separator: 32,765 and 32,766 characters

        assert self._write(tmp_path, mock_logger, ids) == ", ".join(ids)

    def test_a_list_of_exactly_the_limit_is_not_changed(self, tmp_path, mock_logger):
        ids = ["a" * 16000, "b" * 16765]
        assert len(", ".join(ids)) == 32767

        assert self._write(tmp_path, mock_logger, ids) == ", ".join(ids)


class TestApplyExcelFormattingColumnWidths:
    """Tests for column width calculations"""

    def test_caps_column_widths_for_metrics(self, mock_logger, tmp_path):
        """Test that column widths are capped for Metrics sheet"""
        output_file = tmp_path / "test_output.xlsx"

        # DataFrame with very long content
        df = pd.DataFrame([{"name": "A" * 300, "description": "B" * 500}])

        with pd.ExcelWriter(str(output_file), engine="xlsxwriter") as writer:
            apply_excel_formatting(writer, df, "Metrics", mock_logger)

        # Should complete without error
        assert output_file.exists()

    def test_handles_narrow_columns(self, mock_logger, tmp_path):
        """Test handling of narrow columns"""
        output_file = tmp_path / "test_output.xlsx"

        df = pd.DataFrame([{"a": "x", "b": "y"}])

        with pd.ExcelWriter(str(output_file), engine="xlsxwriter") as writer:
            apply_excel_formatting(writer, df, "Narrow", mock_logger)

        assert output_file.exists()


class TestRowHeightVectorization:
    """Characterization test: vectorized row-height computation matches the
    original per-row ``str(val).count("\\n")`` scan.
    """

    def test_row_heights_match_reference(self):
        df = pd.DataFrame(
            {
                "name": ["a", "b\nb2", "c"],
                "value": [1, 2, "x\ny\nz"],
            },
        )
        # Reference: current per-row logic
        ref = [max((str(v).count("\n") for v in df.iloc[i]), default=0) + 1 for i in range(len(df))]
        # New: vectorized
        df_str = df.astype(str)
        new = (df_str.apply(lambda s: s.str.count("\n")).max(axis=1) + 1).astype(int).tolist()
        assert new == ref


class TestColumnWidthFirstLineVectorization:
    """Characterization test: bounded first-line split (``n=1``) matches the
    unbounded ``str.split("\\n")`` reference for column-width computation.
    """

    def test_first_line_widths_match_reference(self):
        df = pd.DataFrame(
            {
                "name": ["short", "first line\na second line that is much longer than the first", ""],
                "value": [1, None, "x\ny\nz"],
            },
        )
        df_str = df.astype(str)
        for col in df_str.columns:
            ref = int(df_str[col].str.split("\n").str[0].str.len().max())
            new = int(df_str[col].str.split("\n", n=1).str[0].str.len().max())
            assert new == ref


class TestApplyExcelFormattingRowHeight:
    """Tests for row height calculations"""

    def test_adjusts_row_height_for_multiline(self, mock_logger, tmp_path):
        """Test that row height is adjusted for multiline content"""
        output_file = tmp_path / "test_output.xlsx"

        df = pd.DataFrame([{"text": "Line1\nLine2\nLine3\nLine4\nLine5"}])

        with pd.ExcelWriter(str(output_file), engine="xlsxwriter") as writer:
            apply_excel_formatting(writer, df, "Height", mock_logger)

        assert output_file.exists()

    def test_caps_row_height_at_maximum(self, mock_logger, tmp_path):
        """Test that row height is capped at maximum"""
        output_file = tmp_path / "test_output.xlsx"

        # DataFrame with many lines
        df = pd.DataFrame([{"text": "\n".join(["Line"] * 100)}])

        with pd.ExcelWriter(str(output_file), engine="xlsxwriter") as writer:
            apply_excel_formatting(writer, df, "MaxHeight", mock_logger)

        assert output_file.exists()


class TestApplyExcelFormattingErrorHandling:
    """Tests for error handling"""

    @pytest.mark.filterwarnings("ignore::pytest.PytestUnraisableExceptionWarning")
    def test_logs_error_on_invalid_writer(self, mock_logger, tmp_path, sample_metrics_df):
        """Test that errors are logged when writer is invalid"""
        # Create a mock writer that will fail
        # Note: Mock objects can trigger ZipFile.__del__ warnings during garbage collection
        mock_writer = Mock()
        mock_writer.book = Mock()
        mock_writer.book.add_format = Mock(side_effect=Exception("Format error"))
        mock_writer.sheets = {}

        with pytest.raises(Exception, match="Format error"):
            apply_excel_formatting(mock_writer, sample_metrics_df, "Metrics", mock_logger)

        mock_logger.error.assert_called()

    def test_handles_missing_name_column(self, mock_logger, tmp_path):
        """Test handling of DataFrame without 'name' column in Metrics sheet"""
        output_file = tmp_path / "test_output.xlsx"

        df = pd.DataFrame([{"id": "m1", "type": "calculated"}])

        with pd.ExcelWriter(str(output_file), engine="xlsxwriter") as writer:
            apply_excel_formatting(writer, df, "Metrics", mock_logger)

        assert output_file.exists()


class TestApplyExcelFormattingLogging:
    """Tests for logging behavior"""

    def test_logs_sheet_formatting_start(self, mock_logger, tmp_path, sample_metrics_df):
        """Test that sheet formatting start is logged"""
        output_file = tmp_path / "test_output.xlsx"

        with pd.ExcelWriter(str(output_file), engine="xlsxwriter") as writer:
            apply_excel_formatting(writer, sample_metrics_df, "Metrics", mock_logger)

        calls = [str(c) for c in mock_logger.info.call_args_list]
        assert any("Formatting" in c or "format" in c.lower() for c in calls)

    def test_logs_sheet_formatting_completion(self, mock_logger, tmp_path, sample_metrics_df):
        """Test that sheet formatting completion is logged"""
        output_file = tmp_path / "test_output.xlsx"

        with pd.ExcelWriter(str(output_file), engine="xlsxwriter") as writer:
            apply_excel_formatting(writer, sample_metrics_df, "Metrics", mock_logger)

        calls = [str(c) for c in mock_logger.info.call_args_list]
        assert any("Successfully" in c or "success" in c.lower() for c in calls)


class TestApplyExcelFormattingMultipleSheets:
    """Tests for formatting multiple sheets"""

    def test_formats_all_sheet_types(
        self,
        mock_logger,
        tmp_path,
        sample_metrics_df,
        sample_dimensions_df,
        sample_data_quality_df,
        sample_metadata_df,
    ):
        """Test formatting all sheet types in one workbook"""
        output_file = tmp_path / "test_output.xlsx"

        with pd.ExcelWriter(str(output_file), engine="xlsxwriter") as writer:
            apply_excel_formatting(writer, sample_metadata_df, "Metadata", mock_logger)
            apply_excel_formatting(writer, sample_data_quality_df, "Data Quality", mock_logger)
            apply_excel_formatting(writer, sample_metrics_df, "Metrics", mock_logger)
            apply_excel_formatting(writer, sample_dimensions_df, "Dimensions", mock_logger)

        # Verify file was created with substantial size (multiple sheets with formatting)
        assert output_file.exists()
        assert output_file.stat().st_size > 5000  # Multiple formatted sheets should be significant


class TestWriteExcelOutputFormatCache:
    def test_reuses_single_format_cache_across_all_sheets(self, mock_logger, tmp_path):
        import cja_auto_sdr.output.sdr as sdr

        data = {
            "Metrics": pd.DataFrame([{"name": "Metric 1", "type": "standard", "id": "m1"}]),
            "Dimensions": pd.DataFrame([{"name": "Dimension 1", "type": "string", "id": "d1"}]),
            "Empty Sheet": pd.DataFrame(),
        }
        seen_caches = []
        original_apply = sdr.apply_excel_formatting

        def _recording_apply(writer, df, sheet_name, logger, format_cache=None):
            seen_caches.append((sheet_name, format_cache))
            return original_apply(writer, df, sheet_name, logger, format_cache)

        with patch("cja_auto_sdr.output.sdr.apply_excel_formatting", side_effect=_recording_apply):
            output_file = sdr.write_excel_output(data, "multi_sheet_cache", str(tmp_path), mock_logger)

        assert output_file.endswith(".xlsx")
        assert len(seen_caches) == 3
        first_cache = seen_caches[0][1]
        assert first_cache is not None
        assert all(cache is first_cache for _, cache in seen_caches)


def test_benchmark_workbook_digest_preserves_semantics(tmp_path):
    from zipfile import ZipFile, ZipInfo

    from scripts.benchmark_workloads import artifact, digest

    namespace = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"

    def workbook(name, cell, row_attributes="", strings=("7", "other"), year=2025):
        path = tmp_path / name
        members = {
            "xl/workbook.xml": f'<workbook xmlns="{namespace}"><sheets><sheet name="Metrics"/></sheets></workbook>',
            "xl/worksheets/sheet1.xml": (
                f'<worksheet xmlns="{namespace}"><sheetData><row r="1" {row_attributes}>'
                f"{cell}</row></sheetData></worksheet>"
            ),
            "xl/sharedStrings.xml": f'<sst xmlns="{namespace}">'
            + "".join(f"<si><t>{value}</t></si>" for value in strings)
            + "</sst>",
        }
        with ZipFile(path, "w") as archive:
            for member, payload in members.items():
                archive.writestr(ZipInfo(member, date_time=(year, 1, 1, 0, 0, 0)), payload)
        return digest(artifact(path))

    text = workbook("text.xlsx", '<c r="A1" t="s"><v>0</v></c>')
    number = workbook("number.xlsx", '<c r="A1"><v>7</v></c>')
    assert text != number
    for index, attributes in enumerate(['ht="40" customHeight="1"', 's="2" customFormat="1"', 'hidden="1"']):
        assert text != workbook(f"row{index}.xlsx", '<c r="A1" t="s"><v>0</v></c>', attributes)
    assert text == workbook("reordered.xlsx", '<c r="A1" t="s"><v>1</v></c>', strings=("other", "7"), year=2026)
    assert workbook("formula1.xlsx", '<c r="A1"><f>1+1</f><v>2</v></c>') != workbook(
        "formula2.xlsx", '<c r="A1"><f>2*1</f><v>2</v></c>'
    )


def test_excel_metrics_sheet_with_missing_name_writes_blank_cell(tmp_path):
    from cja_auto_sdr.output.sdr import write_excel_output

    metrics = pd.DataFrame(
        [
            {"id": "metrics/a", "name": "Orders", "type": "int"},
            {"id": "metrics/b", "type": "int"},
        ],
    )
    path = write_excel_output({"Metrics": metrics}, "nan", str(tmp_path), logging.getLogger("t"))

    assert os.path.exists(path)
    back = pd.read_excel(path, sheet_name="Metrics")
    name_col = next(c for c in back.columns if str(c).lower() == "name")
    assert back[name_col].iloc[0] == "Orders"
    assert pd.isna(back[name_col].iloc[1])


def _reference_sizing(df, max_cap=100):
    """Copy of the pandas-vectorized column width / row height computation."""
    df_str = df.astype("string").fillna("")
    widths = []
    for col in df.columns:
        if len(df) > 0:
            content_max = int(df_str[col].str.split("\n", n=1).str[0].str.len().max())
        else:
            content_max = 0
        widths.append(min(max(content_max, len(str(col))) + 2, max_cap))
    if len(df) > 0:
        counts = df_str.apply(lambda s: s.str.count("\n")).max(axis=1).astype(int).tolist()
    else:
        counts = []
    heights = [min((c + 1) * 15, 400) for c in counts]
    return widths, heights


def _captured_sizing(df, tmp_path, mock_logger):
    from xlsxwriter.worksheet import Worksheet

    cols, rows = {}, {}
    orig_col, orig_row = Worksheet.set_column, Worksheet.set_row

    def spy_col(self, first, last, width=None, *a, **k):
        cols[first] = width
        return orig_col(self, first, last, width, *a, **k)

    def spy_row(self, row, height=None, *a, **k):
        rows[row] = height
        return orig_row(self, row, height, *a, **k)

    with (
        patch.object(Worksheet, "set_column", spy_col),
        patch.object(Worksheet, "set_row", spy_row),
        pd.ExcelWriter(str(tmp_path / "o.xlsx"), engine="xlsxwriter") as writer,
    ):
        apply_excel_formatting(writer, df, "Other", mock_logger)
    return [cols[i] for i in sorted(cols)], [rows[i] for i in sorted(rows)]


def test_excel_sizing_matches_reference(tmp_path, mock_logger):
    frames = [
        pd.DataFrame(
            {
                "name": ["short", "a\nb\nc", "café", "日本語テスト", None, np.nan, "x" * 300],
                "n": [1, 22, 333, 4, 5, 6, 7],
                "f": [1.5, np.nan, 3.0, 4.25, 5.0, 6.0, 7.0],
                "b": [True, False, True, False, True, False, True],
                "ml": ["l1\nl2", "", "\n\n\n", "x", "y\n", "\U0001f600", "z"],
            }
        ),
        pd.DataFrame(
            {
                "i": pd.array([1, None, 3], dtype="Int64"),
                "s": pd.array(["x", pd.NA, "y\nz"], dtype="string"),
                "o": [None, pd.NA, np.nan],
            }
        ),
        pd.DataFrame({"lines": ["\n" * 500]}),
        pd.DataFrame({"a": []}),
        pd.DataFrame(),
    ]
    for df in frames:
        got_w, got_h = _captured_sizing(df, tmp_path, mock_logger)
        ref_w, ref_h = _reference_sizing(df)
        assert got_w == ref_w
        assert got_h == ref_h
