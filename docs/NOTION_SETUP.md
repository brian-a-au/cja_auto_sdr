# Notion Setup Guide

This guide explains how to connect the tool to Notion, how to publish an SDR there, and what the tool writes.

- [What You Need](#what-you-need)
- [Step 1: Install the Notion Extra](#step-1-install-the-notion-extra)
- [Step 2: Create a Notion Integration](#step-2-create-a-notion-integration)
- [Step 3: Share a Parent Page](#step-3-share-a-parent-page)
- [Step 4: Publish a Data View](#step-4-publish-a-data-view)
- [SDR Registry Database](#sdr-registry-database)
- [Publish Several Data Views](#publish-several-data-views)
- [Publish a Saved JSON File](#publish-a-saved-json-file)
- [The Page File](#the-page-file)
- [Clean Up Old Pages](#clean-up-old-pages)
- [Troubleshooting](#troubleshooting)

## What You Need

- A Notion workspace where you can create pages and integrations.
- A Notion page that becomes the parent of the SDR pages.
- A data view that you can already use with this tool.

The tool can write two things. A **detail page** has the full SDR of one data view. The **registry** is an optional Notion database with one row for each data view.

## Step 1: Install the Notion Extra

```bash
uv pip install 'cja-auto-sdr[notion]'
```

Without the extra, a Notion command stops with this message:

```text
Notion output requires the notion extra.
Install it with: uv pip install 'cja-auto-sdr[notion]'
```

## Step 2: Create a Notion Integration

1. Open [https://www.notion.so/my-integrations](https://www.notion.so/my-integrations).
2. Create a new internal integration. Give it a name and choose your workspace.
3. Copy the token of the integration.
4. Set the token in your shell:

```bash
export NOTION_TOKEN=<your-token>
```

Keep the token private. Anybody who has it can read and change every page that the integration can use. You can also put the token in a `.env` file. The [Configuration Guide](CONFIGURATION.md#notion-integration-environment-variables) explains this and lists all Notion variables.

## Step 3: Share a Parent Page

The integration can only use pages that you share with it.

1. Open the parent page in Notion.
2. Open the menu `...` at the top right and find the connections.
3. Add the integration from step 2.

Then copy the page ID. It is the 32 characters at the end of the page address, before any `?`. For the address `https://www.notion.so/SDR-Pages-abc123def456abc123def456abc123de`, set this:

```bash
export NOTION_PARENT_PAGE_ID=abc123def456abc123def456abc123de
```

## Step 4: Publish a Data View

```bash
cja_auto_sdr dv_12345 --format notion
```

The tool creates a page below the parent page, with the name of the data view and "SDR" in its title. The page has these parts:

1. A box with the metadata
2. A table with the coverage, which says what the run collected
3. One box for each data quality issue
4. A table for each kind of component: metrics, dimensions, segments, calculated metrics and derived fields
5. A line with the version of the tool

A part without content is left out. The inventories need their `--include-*` options. A table with more than 99 rows is split into several tables, and a text with more than 2,000 characters is cut.

**The next run replaces the page content.** The tool updates the same page. It first deletes everything on it, also the notes that people added there. To keep a page as it is, publish with `--notion-force-new`. The tool then creates a new page and leaves the old one alone.

`--watch` and `--workers` with more than 1 do not work with Notion. The tool exits 1.

## SDR Registry Database

The registry shows all published data views in one Notion table. The tool creates the database for you. Add `--notion-create-database` to one run with one data view:

```bash
cja_auto_sdr dv_12345 --format notion --notion-create-database
```

The log shows the ID of the new database. Set the ID, so that later runs use this database:

```bash
export NOTION_DATABASE_ID=<database-id>
```

From then on, each run with `--format notion` also creates or updates the row of the data view. `--notion-database-id` gives the ID for one run. Without an ID, the tool writes only the detail page. The name of a new database is `CJA SDR Registry`, and `--notion-database-title` changes it.

The integration needs access to the database. A database below the shared parent page has it already. For another database, add the integration as in step 3.

### Columns of the Registry

| Column | Type | Content |
|--------|------|---------|
| Name | Title | The name of the data view |
| Data View ID | Text | The tool finds the row by this ID |
| SDR Page | Text | `notion://pages/<page ID>` of the detail page. It is a text and not a Notion relation |
| Last Updated | Date | The time of the last write |
| Tool Version | Text | The version of this tool |
| Captured At | Date | The time of the run that read the data |
| Currency, Timezone | Text | Always empty. The tool does not read these settings |
| Metrics Count, Dimensions Count | Number | The number of components |
| Segments Count, Calculated Metrics Count, Derived Fields Count | Number | The number of components, when the run has the matching `--include-*` option |
| Data Quality | Select | `degraded` with a CRITICAL or HIGH issue, `partial` with a MEDIUM issue, `healthy` for all other results, `unknown` when no check ran |

**A count says only what a run measured.** When a run did not ask for a kind of component, or could not read it, a new row has an empty count. An existing row keeps the count of the earlier run. A count of 0 means that the tool looked and found none. `Data Quality` does not keep an old value. It becomes `unknown` when no check ran.

You can add your own columns to the database. The tool does not change them.

### Add Missing Columns

A new version of the tool can need columns that your database does not have. The publish then stops with a message that names them. Look at the change first, and then make it:

```bash
cja_auto_sdr --notion-repair-database --dry-run
cja_auto_sdr --notion-repair-database
```

The repair only adds columns. It never removes a column or a row, and it never changes a type. It reports a column with a wrong type, and you correct that column in Notion. The first column must have the name `Name`. `--notion-print-database-schema` prints the expected columns and needs no credentials.

### Change the Database

When you set another database ID, the next run looks for the data view in the new database and creates a row when there is none. The row in the old database stays as it is.

## Publish Several Data Views

```bash
cja_auto_sdr --batch dv_12345 dv_67890 --format notion
```

This writes a page and a row for each data view, one after the other. Create the database first. The tool refuses `--notion-create-database` with several data views, because each of them would get its own database.

An org report writes a row for every data view, and no detail pages:

```bash
cja_auto_sdr --org-report --format notion
```

- It needs a database and no parent page. `--notion-create-database` works here too, and then needs the parent page.
- It measures only the metrics and dimensions. A new row has no other counts, and an existing row keeps them.
- `Data Quality` becomes `unknown`, also in a row that had another value.
- `SDR Page` is filled when `.notion_pages.json` has a page for the data view.
- A data view that the report could not read is left out, with a warning.

## Publish a Saved JSON File

You can publish an SDR that you saved as JSON. The tool then does not call the CJA API.

```bash
cja_auto_sdr --push-to-notion ./reports/sdr.json
```

This writes the page, and the row when a database is set. The command does not work together with data view IDs or with the options of another command, such as `--batch`, `--org-report` or `--dry-run`. A file from an old version can lack the `coverage` key. The tool then counts what is in the file, so a section that was never collected counts as 0.

## The Page File

The tool remembers the pages and rows in the file `.notion_pages.json`. The file is in the current folder, or in the folder of `--output-dir`. For `--push-to-notion`, it is in the folder of the JSON file. Always publish from the same place, or the tool creates a second page for the data view. It does not create a second row, because it looks for the data view ID in the database.

The file has no secrets. This is an entry:

```json
{
  "dv_12345": {
    "page_id": "<page-id>",
    "database_row_id": "<row-id>",
    "orphaned_page_ids": [],
    "data_source_id": "<data-source-id>"
  }
}
```

- The tool saves the page ID before it writes the content. When a run stops in the middle, the next run fills the same page.
- When the file is damaged, the tool renames it to `.notion_pages.json.corrupt`, logs a warning and starts a new file. To keep the old pages in use, repair the renamed file and give it back its old name before you publish again.

## Clean Up Old Pages

`--notion-force-new` leaves the old page in Notion and writes its ID to `.notion_pages.json`. You can move these old pages to the Notion trash:

```bash
cja_auto_sdr --notion-prune-orphans --dry-run
cja_auto_sdr --notion-prune-orphans
```

The first command only lists the pages. You can restore a page from the trash. The command does not touch the current page of a data view, and it does not know pages that the file does not list. Use `--output-dir` when the file is in another folder.

## Troubleshooting

Every error in this table ends the run with exit code 1.

| Message | What to do |
|---------|------------|
| `Notion output requires the notion extra.` | Do step 1 |
| `NOTION_TOKEN is not set.` | Do step 2. A new terminal does not know the variables of the old one |
| `NOTION_PARENT_PAGE_ID is not set.` | Do step 3 |
| `Notion API rejected the request: the integration token is missing, invalid, or does not have access to NOTION_PARENT_PAGE_ID.` | Check the token, and share the parent page with the integration |
| `Notion API could not find the target page or database.` | Check the ID, and share the page or database with the integration. When somebody deleted the detail page, use `--notion-force-new` |
| `NOTION_DATABASE_ID is not set and --notion-create-database was not passed.` | Set the ID of the registry, or create one |
| `Database ... is missing required properties` | See [Add Missing Columns](#add-missing-columns) |
| `Notion API rate limit exceeded after retries.` | The tool tried three times. Wait, and run the command again |
| `The Notion API did not answer` | Check the network connection |

## See Also

- [CLI Reference, Notion Integration](CLI_REFERENCE.md#notion-integration)
- [Data Quality Validation](DATA_QUALITY.md)
- [Org-Wide Analysis](ORG_WIDE_ANALYSIS.md)
