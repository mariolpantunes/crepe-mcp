Read when: creating, reading or editing an Excel workbook (server `crepe-spreadsheets`, 2 tools).

# Spreadsheets

All paths are absolute.

| Tool | Use |
|------|-----|
| `build(path, sheets=[{name, headers, rows}])` | New workbook with styled header rows. |
| `build(path, markdown_table=..., sheet_name="Data")` | One GitHub pipe table to a workbook. |
| `build(path, edits=[{sheet, append_rows?, cells?}])` | Change sheets of an existing workbook, all in one call. |
| `spreadsheets(path, max_rows=100)` | Sheets, dimensions, values and formulas; a folder path lists its workbooks. |

## Shapes

A cell that is a string starting with `=` becomes a formula:

```json
[{"name": "Metrics", "headers": ["Region", "Output"],
  "rows": [["North", 120], ["South", 95], ["Total", "=SUM(B2:B3)"]]}]
```

`append_rows` is `[["East", 77]]`; `cells` maps A1 coordinates, `{"B2": 42, "C2": "=SUM(A1:B1)"}`.

## Rules

- Inspect before editing: read the real sheet names and the last used row.
- Creating over an existing file is refused unless `overwrite=true`.
- Formulas are stored, not calculated: `spreadsheets` returns the formula text, never its result.
