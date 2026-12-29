"""SDR Registry database schema + helpers."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pandas as pd
import pytest

from cja_auto_sdr.output.notion_database import (
    DATABASE_SCHEMA,
    _iso_date_value,
    build_row_properties,
    derive_data_quality_status,
    ensure_database,
    upsert_database_row,
)


def test_schema_has_all_expected_properties() -> None:
    expected = {
        "Name",
        "Data View ID",
        "SDR Page",
        "Last Updated",
        "Tool Version",
        "Captured At",
        "Currency",
        "Timezone",
        "Metrics Count",
        "Dimensions Count",
        "Segments Count",
        "Calculated Metrics Count",
        "Derived Fields Count",
        "Data Quality",
    }
    assert set(DATABASE_SCHEMA.keys()) == expected
    assert DATABASE_SCHEMA["Name"]["title"] == {}
    assert "options" in DATABASE_SCHEMA["Data Quality"]["select"]


def test_derive_data_quality_healthy_when_dq_empty() -> None:
    assert derive_data_quality_status(pd.DataFrame()) == "healthy"
    assert derive_data_quality_status(None) == "healthy"


def test_derive_data_quality_degraded_on_error_severity() -> None:
    df = pd.DataFrame([{"Severity": "ERROR", "Message": "x"}])
    assert derive_data_quality_status(df) == "degraded"


def test_derive_data_quality_partial_on_warn_severity() -> None:
    df = pd.DataFrame([{"Severity": "WARN", "Message": "x"}])
    assert derive_data_quality_status(df) == "partial"


def test_derive_data_quality_degraded_on_high_severity() -> None:
    df = pd.DataFrame([{"Severity": "HIGH", "Message": "x"}])
    assert derive_data_quality_status(df) == "degraded"


def test_derive_data_quality_partial_on_medium_severity() -> None:
    df = pd.DataFrame([{"Severity": "MEDIUM", "Message": "x"}])
    assert derive_data_quality_status(df) == "partial"


def test_build_row_properties_counts_each_section() -> None:
    data_dict = {
        "Metrics": pd.DataFrame([{"a": 1}, {"a": 2}]),
        "Dimensions": pd.DataFrame([{"a": 1}]),
        "Segments": pd.DataFrame(),
        "Calculated Metrics": pd.DataFrame([{"a": 1}, {"a": 2}, {"a": 3}]),
        "Derived Fields": pd.DataFrame(),
    }
    metadata = {
        "Data View Name": "Production DV",
        "Data View ID": "dv_prod",
        "Currency": "USD",
        "Timezone": "America/Los_Angeles",
        "Generated Date & timestamp and timezone": "2026-05-15T10:00:00-07:00",
    }
    page_id = "page-abc"

    props = build_row_properties(data_dict, metadata, page_id, tool_version="3.8.0")

    assert props["Name"]["title"][0]["text"]["content"] == "Production DV"
    assert props["Data View ID"]["rich_text"][0]["text"]["content"] == "dv_prod"
    assert props["SDR Page"]["rich_text"][0]["text"]["content"] == "notion://pages/page-abc"
    assert props["Metrics Count"]["number"] == 2
    assert props["Dimensions Count"]["number"] == 1
    assert props["Segments Count"]["number"] == 0
    assert props["Calculated Metrics Count"]["number"] == 3
    assert props["Tool Version"]["rich_text"][0]["text"]["content"] == "3.8.0"
    assert props["Data Quality"]["select"]["name"] == "healthy"


def test_ensure_database_creates_when_id_is_none() -> None:
    client = MagicMock()
    client.databases.create.return_value = {
        "id": "new-db-id",
        "data_sources": [{"id": "new-ds-id", "name": "CJA SDR Registry"}],
    }

    result = ensure_database(
        client,
        parent_page_id="parent-page",
        database_id=None,
        create_if_missing=True,
    )

    assert result == ("new-db-id", "new-ds-id")
    client.databases.create.assert_called_once()
    create_kwargs = client.databases.create.call_args.kwargs
    assert create_kwargs["parent"] == {"type": "page_id", "page_id": "parent-page"}
    assert "initial_data_source" in create_kwargs
    assert create_kwargs["initial_data_source"] == {"properties": DATABASE_SCHEMA}
    assert "properties" not in create_kwargs


def test_ensure_database_validates_when_id_given() -> None:
    client = MagicMock()
    client.databases.retrieve.return_value = {
        "id": "existing-db",
        "data_sources": [{"id": "ds-1"}],
    }
    client.data_sources.retrieve.return_value = {
        "id": "ds-1",
        "properties": {name: {"id": "x"} for name in DATABASE_SCHEMA},
    }

    result = ensure_database(
        client,
        parent_page_id="parent-page",
        database_id="existing-db",
        create_if_missing=False,
    )

    assert result == ("existing-db", "ds-1")
    client.databases.retrieve.assert_called_once_with(database_id="existing-db")
    client.data_sources.retrieve.assert_called_once_with(data_source_id="ds-1")
    client.databases.create.assert_not_called()


def test_ensure_database_rejects_invalid_existing_schema() -> None:
    client = MagicMock()
    client.databases.retrieve.return_value = {
        "id": "broken-db",
        "data_sources": [{"id": "ds-bad"}],
    }
    client.data_sources.retrieve.return_value = {
        "id": "ds-bad",
        "properties": {"Name": {"id": "x"}},  # missing all others
    }

    with pytest.raises(ValueError, match="missing required properties"):
        ensure_database(
            client,
            parent_page_id="parent-page",
            database_id="broken-db",
            create_if_missing=False,
        )


def test_ensure_database_refuses_to_create_without_flag() -> None:
    client = MagicMock()

    with pytest.raises(ValueError, match="--notion-create-database"):
        ensure_database(
            client,
            parent_page_id="parent-page",
            database_id=None,
            create_if_missing=False,
        )


def test_build_catalog_row_properties_shape() -> None:
    """build_catalog_row_properties leaves unmeasured columns as None/empty/unknown."""
    from cja_auto_sdr.output.notion_database import build_catalog_row_properties

    props = build_catalog_row_properties(
        data_view_name="My DV",
        data_view_id="dv_abc",
        metrics_count=8,
        dimensions_count=4,
        page_id="page-111",
        tool_version="3.8.0",
        captured_at="2026-06-19T00:00:00Z",
    )

    assert props["Name"]["title"][0]["text"]["content"] == "My DV"
    assert props["Data View ID"]["rich_text"][0]["text"]["content"] == "dv_abc"
    assert "page-111" in props["SDR Page"]["rich_text"][0]["text"]["content"]
    assert props["Metrics Count"] == {"number": 8}
    assert props["Dimensions Count"] == {"number": 4}
    assert props["Segments Count"] == {"number": None}
    assert props["Calculated Metrics Count"] == {"number": None}
    assert props["Derived Fields Count"] == {"number": None}
    assert props["Data Quality"] == {"select": {"name": "unknown"}}
    assert props["Currency"]["rich_text"][0]["text"]["content"] == ""
    assert props["Timezone"]["rich_text"][0]["text"]["content"] == ""
    assert props["Tool Version"]["rich_text"][0]["text"]["content"] == "3.8.0"

    # No page_id case
    props_no_page = build_catalog_row_properties(
        data_view_name="My DV",
        data_view_id="dv_abc",
        metrics_count=0,
        dimensions_count=0,
        tool_version="3.8.0",
    )
    assert props_no_page["SDR Page"]["rich_text"][0]["text"]["content"] == ""


def test_an_update_of_a_catalog_row_keeps_what_the_report_does_not_measure() -> None:
    """An empty value in an update deletes the count that an SDR run wrote before."""
    from cja_auto_sdr.output.notion_database import build_catalog_row_properties

    values = {"data_view_name": "DV", "data_view_id": "dv_1", "metrics_count": 8, "dimensions_count": 4}
    created = build_catalog_row_properties(**values, tool_version="1")
    updated = build_catalog_row_properties(**values, tool_version="1", for_update=True)

    assert set(created) - set(updated) == {
        "Currency",
        "Timezone",
        "Segments Count",
        "Calculated Metrics Count",
        "Derived Fields Count",
        "SDR Page",
    }
    assert {name: created[name] for name in updated if name != "Last Updated"} == {
        name: value for name, value in updated.items() if name != "Last Updated"
    }


# ---------------------------------------------------------------------------
# upsert_database_row — data_source_id parent
# ---------------------------------------------------------------------------


def test_upsert_database_row_creates_with_data_source_parent() -> None:
    client = MagicMock()
    client.pages.create.return_value = {"id": "new-row-id"}

    row_id = upsert_database_row(
        client,
        data_source_id="ds-1",
        existing_row_id=None,
        properties={"Name": {"title": []}},
    )

    assert row_id == "new-row-id"
    client.pages.create.assert_called_once_with(
        parent={"type": "data_source_id", "data_source_id": "ds-1"},
        properties={"Name": {"title": []}},
    )
    client.pages.update.assert_not_called()


def test_upsert_database_row_updates_existing_row() -> None:
    client = MagicMock()
    client.pages.update.return_value = {"id": "existing-row-id"}

    row_id = upsert_database_row(
        client,
        data_source_id="ds-1",
        existing_row_id="existing-row-id",
        properties={"Name": {"title": []}},
    )

    assert row_id == "existing-row-id"
    client.pages.update.assert_called_once_with(
        page_id="existing-row-id",
        properties={"Name": {"title": []}},
    )
    client.pages.create.assert_not_called()


# ---------------------------------------------------------------------------
# _iso_date_value — timestamp normalization
# ---------------------------------------------------------------------------


def test_iso_date_value_parses_space_separated_with_tz() -> None:
    result = _iso_date_value("2026-06-19 14:20:00 PDT")
    assert result == {"start": "2026-06-19T14:20:00"}


def test_iso_date_value_returns_none_for_unparseable() -> None:
    result = _iso_date_value("not-a-date")
    assert result is None


def test_iso_date_value_parses_iso8601() -> None:
    result = _iso_date_value("2026-06-19T14:20:00+00:00")
    assert result == {"start": "2026-06-19T14:20:00+00:00"}


def test_iso_date_value_returns_none_for_empty() -> None:
    assert _iso_date_value(None) is None
    assert _iso_date_value("") is None


def test_iso_date_value_date_only() -> None:
    # fromisoformat("2026-06-19") succeeds → isoformat includes midnight time
    result = _iso_date_value("2026-06-19")
    assert result is not None
    assert result["start"].startswith("2026-06-19")


def test_build_row_properties_captured_at_space_timestamp() -> None:
    """Metadata 'Generated Date & timestamp and timezone' with space-separated tz is normalized."""
    data_dict = {"Metrics": pd.DataFrame(), "Dimensions": pd.DataFrame()}
    metadata = {
        "Data View Name": "Test DV",
        "Data View ID": "dv_test",
        "Generated Date & timestamp and timezone": "2026-06-19 14:20:00 PDT",
    }
    props = build_row_properties(data_dict, metadata, "page-x", tool_version="3.8.0")
    captured = props["Captured At"]["date"]
    assert captured is not None
    assert captured["start"] == "2026-06-19T14:20:00"


def test_build_row_properties_captured_at_unparseable_yields_none() -> None:
    """Unparseable captured_at value → Captured At date is None."""
    data_dict = {"Metrics": pd.DataFrame()}
    metadata = {
        "Data View Name": "Test DV",
        "Data View ID": "dv_test",
        "Generated Date & timestamp and timezone": "not-a-date",
    }
    props = build_row_properties(data_dict, metadata, "page-x", tool_version="3.8.0")
    assert props["Captured At"] == {"date": None}


def test_find_existing_row_id_returns_match() -> None:
    """find_existing_row_id queries the data source by Data View ID and returns the row id."""
    from cja_auto_sdr.output.notion_database import find_existing_row_id

    client = MagicMock()
    client.data_sources.query.return_value = {"results": [{"id": "row-123"}]}
    rid = find_existing_row_id(client, data_source_id="ds-1", data_view_id="dv1")
    assert rid == "row-123"
    kwargs = client.data_sources.query.call_args.kwargs
    assert kwargs["data_source_id"] == "ds-1"
    assert kwargs["filter"]["property"] == "Data View ID"
    assert kwargs["filter"]["rich_text"]["equals"] == "dv1"


def test_find_existing_row_id_returns_none_when_no_match() -> None:
    from cja_auto_sdr.output.notion_database import find_existing_row_id

    client = MagicMock()
    client.data_sources.query.return_value = {"results": []}
    assert find_existing_row_id(client, data_source_id="ds-1", data_view_id="dv1") is None


def test_db_calls_route_through_rate_limit_retry() -> None:
    """ensure_database / find_existing_row_id / upsert_database_row must route Notion
    SDK calls through _call_with_rate_limit_retry so 429s back off instead of aborting."""
    from cja_auto_sdr.output import notion_database

    client = MagicMock()
    client.databases.create.return_value = {"id": "db1", "data_sources": [{"id": "ds1"}]}
    client.data_sources.query.return_value = {"results": []}
    client.pages.create.return_value = {"id": "row1"}
    client.pages.update.return_value = {"id": "row1"}

    real = notion_database._call_with_rate_limit_retry
    with patch.object(notion_database, "_call_with_rate_limit_retry", wraps=real) as wrapped:
        notion_database.ensure_database(client, parent_page_id="p", database_id=None, create_if_missing=True)
        notion_database.find_existing_row_id(client, data_source_id="ds1", data_view_id="dv1")
        notion_database.upsert_database_row(client, data_source_id="ds1", existing_row_id=None, properties={})
        notion_database.upsert_database_row(client, data_source_id="ds1", existing_row_id="r", properties={})

    routed = [c.args[0] for c in wrapped.call_args_list]
    assert client.databases.create in routed
    assert client.data_sources.query in routed
    assert client.pages.create in routed
    assert client.pages.update in routed


def test_data_quality_schema_options_derive_from_constant() -> None:
    """The Data Quality select options are the single-source DATA_QUALITY_OPTIONS."""
    from cja_auto_sdr.output.notion_database import DATA_QUALITY_OPTIONS, DATABASE_SCHEMA

    names = [o["name"] for o in DATABASE_SCHEMA["Data Quality"]["select"]["options"]]
    assert names == DATA_QUALITY_OPTIONS


def test_schema_property_type_reads_single_type_key() -> None:
    from cja_auto_sdr.output.notion_database import _schema_property_type

    assert _schema_property_type({"rich_text": {}}) == "rich_text"
    assert _schema_property_type({"number": {"format": "number"}}) == "number"
    assert _schema_property_type({"select": {"options": []}}) == "select"


def test_describe_database_schema_lists_every_property_with_type() -> None:
    from cja_auto_sdr.output.notion_database import DATABASE_SCHEMA, _schema_property_type, describe_database_schema

    text = describe_database_schema()
    for name, entry in DATABASE_SCHEMA.items():
        assert name in text
        assert _schema_property_type(entry) in text
    # select options are shown for Data Quality
    assert "healthy" in text and "unknown" in text


# ---------------------------------------------------------------------------
# repair_database_schema
# ---------------------------------------------------------------------------


def _fake_repair_client(existing_props: dict, *, capture: dict):
    """A MagicMock client whose data source exposes existing_props and records updates."""
    client = MagicMock()
    client.databases.retrieve.return_value = {"id": "db1", "data_sources": [{"id": "ds1"}]}
    client.data_sources.retrieve.return_value = {"properties": existing_props}

    def _update(*, data_source_id, properties):
        capture["data_source_id"] = data_source_id
        capture["properties"] = properties
        return {"id": data_source_id}

    client.data_sources.update.side_effect = _update
    return client


def test_repair_adds_missing_non_title_properties() -> None:
    from cja_auto_sdr.output.notion_database import DATABASE_SCHEMA, repair_database_schema

    # Live DB has only Name (title) + Data View ID; everything else is missing.
    existing = {"Name": {"type": "title"}, "Data View ID": {"type": "rich_text"}}
    cap: dict = {}
    client = _fake_repair_client(existing, capture=cap)

    result = repair_database_schema(client, database_id="db1")

    expected_missing = [n for n in DATABASE_SCHEMA if n not in existing]  # excludes Name + Data View ID
    assert result.to_add == expected_missing
    assert result.applied is True
    assert set(cap["properties"].keys()) == set(expected_missing)
    assert "Name" not in cap["properties"]  # never re-adds the title


def test_repair_dry_run_makes_no_update() -> None:
    from cja_auto_sdr.output.notion_database import repair_database_schema

    client = _fake_repair_client({"Name": {"type": "title"}}, capture={})
    result = repair_database_schema(client, database_id="db1", dry_run=True)

    assert result.to_add  # things are missing
    assert result.applied is False
    client.data_sources.update.assert_not_called()


def test_repair_records_type_conflicts_without_changing_them() -> None:
    from cja_auto_sdr.output.notion_database import repair_database_schema

    # Metrics Count exists but as rich_text instead of number.
    existing = {"Name": {"type": "title"}, "Metrics Count": {"type": "rich_text"}}
    cap: dict = {}
    client = _fake_repair_client(existing, capture=cap)

    result = repair_database_schema(client, database_id="db1")

    assert ("Metrics Count", "number", "rich_text") in result.conflicts
    assert "Metrics Count" not in cap.get("properties", {})  # conflict never added/changed


def test_repair_up_to_date_does_nothing() -> None:
    from cja_auto_sdr.output.notion_database import DATABASE_SCHEMA, _schema_property_type, repair_database_schema

    existing = {name: {"type": _schema_property_type(entry)} for name, entry in DATABASE_SCHEMA.items()}
    client = _fake_repair_client(existing, capture={})
    result = repair_database_schema(client, database_id="db1")

    assert result.to_add == [] and result.conflicts == [] and result.applied is False
    client.data_sources.update.assert_not_called()


def test_repair_raises_when_no_data_source() -> None:
    from cja_auto_sdr.output.notion_database import repair_database_schema

    client = MagicMock()
    client.databases.retrieve.return_value = {"id": "db1", "data_sources": []}
    with pytest.raises(ValueError, match="no data source"):
        repair_database_schema(client, database_id="db1")


def test_repair_records_wrong_typed_title_as_conflict() -> None:
    """A "Name" property present but not of type title is a conflict, never re-added."""
    from cja_auto_sdr.output.notion_database import repair_database_schema

    existing = {"Name": {"type": "rich_text"}}
    cap: dict = {}
    client = _fake_repair_client(existing, capture=cap)

    result = repair_database_schema(client, database_id="db1")

    assert ("Name", "title", "rich_text") in result.conflicts
    assert "Name" not in cap.get("properties", {})  # title is never added or changed


def test_derive_data_quality_unknown_without_severity_column() -> None:
    """A non-empty DQ frame lacking a Severity column is reported as unknown."""
    df = pd.DataFrame([{"Message": "no severity column here"}])
    assert derive_data_quality_status(df) == "unknown"


def test_derive_data_quality_healthy_on_low_severity() -> None:
    """Severities that are neither degraded nor partial fall through to healthy."""
    df = pd.DataFrame([{"Severity": "LOW", "Message": "x"}])
    assert derive_data_quality_status(df) == "healthy"


def test_iso_date_value_falls_back_to_date_only_match() -> None:
    """A value that is not ISO-parseable and lacks a time component matches the
    date-only regex and yields a date-only Notion start value."""
    assert _iso_date_value("2026-06-19 PDT") == {"start": "2026-06-19"}


def test_ensure_database_existing_without_data_source_raises() -> None:
    """A configured database with no data source is a hard error."""
    client = MagicMock()
    client.databases.retrieve.return_value = {"id": "db1", "data_sources": []}
    with pytest.raises(ValueError, match="no data source"):
        ensure_database(client, parent_page_id="parent", database_id="db1", create_if_missing=False)


def test_ensure_database_created_without_data_source_raises() -> None:
    """If Notion returns a created database with no data source, ensure_database raises."""
    client = MagicMock()
    client.databases.create.return_value = {"id": "db-new", "data_sources": []}
    with pytest.raises(ValueError, match="did not return a data source"):
        ensure_database(client, parent_page_id="parent", database_id=None, create_if_missing=True)


def test_repair_flags_absent_canonical_title_as_conflict() -> None:
    """A renamed/absent title ('Name' not in live) is reported as a conflict, not silently skipped."""
    from cja_auto_sdr.output.notion_database import DATABASE_SCHEMA, _schema_property_type, repair_database_schema

    # Every canonical property present EXCEPT the title 'Name' (title was renamed).
    existing = {n: {"type": _schema_property_type(e)} for n, e in DATABASE_SCHEMA.items() if n != "Name"}
    existing["Report"] = {"type": "title"}  # the DB's title under a different name
    result = repair_database_schema(_fake_repair_client(existing, capture={}), database_id="db1")

    assert ("Name", "title", "missing") in result.conflicts
    assert "Name" not in result.to_add
    assert result.applied is False


def test_ensure_database_uses_custom_title_from_env(monkeypatch) -> None:
    """A new registry database is created with the NOTION_DATABASE_TITLE title."""
    monkeypatch.setenv("NOTION_DATABASE_TITLE", "My Registry")
    from cja_auto_sdr.output.notion_database import ensure_database

    cap: dict = {}
    client = MagicMock()
    client.databases.create.side_effect = lambda **kw: (cap.update(kw), {"id": "db1", "data_sources": [{"id": "ds1"}]})[
        1
    ]
    db_id, ds_id = ensure_database(client, parent_page_id="p", database_id=None, create_if_missing=True)

    assert (db_id, ds_id) == ("db1", "ds1")
    assert cap["title"][0]["text"]["content"] == "My Registry"


def test_ensure_database_default_title_when_env_unset(monkeypatch) -> None:
    monkeypatch.delenv("NOTION_DATABASE_TITLE", raising=False)
    from cja_auto_sdr.output.notion_database import DATABASE_DEFAULT_TITLE, ensure_database

    cap: dict = {}
    client = MagicMock()
    client.databases.create.side_effect = lambda **kw: (cap.update(kw), {"id": "db1", "data_sources": [{"id": "ds1"}]})[
        1
    ]
    ensure_database(client, parent_page_id="p", database_id=None, create_if_missing=True)

    assert cap["title"][0]["text"]["content"] == DATABASE_DEFAULT_TITLE
