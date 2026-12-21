"""CREPE — Spreadsheets sub-server: build, spreadsheets.

The served tools are at the end of the file. The single operations behind them are on `ops`, which is not
served.

Run as a standalone MCP server with venv/bin/crepe-spreadsheets.
"""

from __future__ import annotations

import os
from typing import Annotated, Any

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from pydantic import BaseModel, ConfigDict, Field

from crepe_mcp import excel as _excel
from crepe_mcp.flow import apply_edits, done
from crepe_mcp.runner import run_server

SPREADSHEETS_INSTRUCTIONS = """\
CREPE Spreadsheets Engine Guidelines:
1. build(path, sheets=[{name, headers, rows}]) creates a workbook; markdown_table=... converts a table.
2. build(path, edits=[{sheet, append_rows, cells:{'B2': '=SUM(A1:A3)'}}]) changes one, all sheets in one call.
3. spreadsheets(path) shows sheets, cells and formulas; a folder path lists its .xlsx files.
"""

mcp = FastMCP("crepe-spreadsheets", instructions=SPREADSHEETS_INSTRUCTIONS)
# The single operations behind the tools; not served. Tests call them directly.
ops = FastMCP("crepe-spreadsheets-ops")


@mcp.prompt("spreadsheet_model")
def spreadsheet_model_prompt(
    model_name: str,
    periods: int = 4,
) -> str:
    """Template for building a multi-period financial or metrics spreadsheet with CREPE."""
    return (
        f"You are creating a spreadsheet model '{model_name}' covering {periods} periods.\n\n"
        "Guidelines:\n"
        "1. Define headers with column names (e.g. ['Metric', 'Q1', 'Q2', 'Q3', 'Q4', 'Total']).\n"
        "2. Structure rows with initial data and formula strings (e.g. '=SUM(B2:E2)').\n"
        "3. Create the workbook with build(path, sheets=[...]).\n"
        "4. Check it with spreadsheets(path)."
    )


@ops.tool
def create_excel(
    output_path: str,
    sheets: list[dict] | None = None,
    overwrite: bool = True,
) -> dict:
    """Create a new Excel (.xlsx) workbook with styled header rows and data rows.

    output_path must be absolute. Each entry in `sheets` is an object with:
      name    (str)        — worksheet name
      headers (list[str])  — column titles, written as a styled header row
      rows    (list[list]) — data rows; a cell starting with "=" becomes a formula

    Example:
      sheets=[{"name": "Metrics",
               "headers": ["Region", "Output"],
               "rows": [["North", 120], ["South", 95], ["Total", "=SUM(B2:B3)"]]}]
    """
    return _excel.create_excel(output_path=output_path, sheets=sheets, overwrite=overwrite)


@ops.tool
def inspect_excel(input_path: str, max_rows: int = 100) -> dict:
    """Inspect an existing .xlsx file and return sheet names, dimensions, cell values, and formulas."""
    return _excel.inspect_excel(input_path=input_path, max_rows=max_rows)


@ops.tool
def update_excel_sheet(
    input_path: str,
    sheet_name: str,
    append_rows: list[list] | None = None,
    update_cells: dict | None = None,
) -> dict:
    """Update an existing .xlsx sheet by appending rows or setting cell values and formulas.

    input_path must be absolute and `sheet_name` must already exist in the workbook.
      append_rows  — rows appended after the last used row, e.g. [["East", 77]]
      update_cells — object keyed by A1-style coordinate, e.g.
                     {"B2": 42, "C2": "=SUM(A1:B1)"}; values starting with "="
                     are stored as formulas.
    """
    return _excel.update_excel_sheet(
        input_path=input_path, sheet_name=sheet_name, append_rows=append_rows, update_cells=update_cells
    )


@ops.tool
def markdown_table_to_excel(
    markdown_table: str,
    output_path: str,
    sheet_name: str = "Data",
) -> dict:
    """Convert a GitHub Flavored Markdown table string into a styled Excel workbook."""
    return _excel.markdown_table_to_excel(markdown_table=markdown_table, output_path=output_path, sheet_name=sheet_name)


# --- the served tools ---


class Sheet(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    headers: list[str] = Field(default_factory=list)
    rows: list[list[Any]] = Field(default_factory=list, description="A cell starting with '=' is a formula.")


class SheetEdit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sheet: str
    append_rows: list[list[Any]] | None = None
    cells: dict[str, Any] | None = Field(None, description="Values by cell, e.g. {'B2': 42}.")


@mcp.tool
def build(
    path: Annotated[str, Field(description="Absolute .xlsx file.")],
    sheets: Annotated[list[Sheet] | None, Field(description="Create a workbook with these sheets.")] = None,
    edits: Annotated[list[SheetEdit] | None, Field(description="Change sheets of an existing workbook.")] = None,
    markdown_table: Annotated[str | None, Field(description="Create a workbook from a Markdown table.")] = None,
    sheet_name: str = "Data",
    overwrite: Annotated[bool, Field(description="Replace an existing file when creating.")] = False,
) -> dict[str, Any]:
    """Create a workbook (sheets or markdown_table) or edit one (edits)."""
    if sum(x is not None for x in (sheets, edits, markdown_table)) != 1:
        raise ToolError("Pass exactly one of sheets, edits or markdown_table.")
    if edits is not None:
        results = apply_edits(
            edits, lambda e: update_excel_sheet(path, e.sheet, append_rows=e.append_rows, update_cells=e.cells)
        )
        return {"path": path, "applied": len(results), "results": results}
    if os.path.exists(path) and not overwrite:
        raise ToolError(f"{path} exists: use edits to change it, or overwrite=true to replace it.")
    if markdown_table is not None:
        return done(markdown_table_to_excel(markdown_table, path, sheet_name))
    return done(create_excel(path, [s.model_dump() for s in sheets or []], overwrite=True))


@mcp.tool
def spreadsheets(
    path: Annotated[str, Field(description="Absolute .xlsx file, or a folder to list.")],
    max_rows: int = 100,
) -> dict[str, Any]:
    """Inspect a workbook (sheets, dimensions, cells, formulas) or list the workbooks of a folder."""
    if os.path.isdir(path):
        return {"folder": path, "workbooks": sorted(n for n in os.listdir(path) if n.endswith(".xlsx"))}
    return done(inspect_excel(path, max_rows))


def main() -> None:
    """Console-script entrypoint for the standalone crepe-spreadsheets server."""
    run_server(mcp)


if __name__ == "__main__":
    main()
