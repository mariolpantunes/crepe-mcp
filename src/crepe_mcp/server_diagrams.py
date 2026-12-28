"""CREPE — Diagrams sub-server: build, compile, diagrams.

Run as a standalone MCP server with venv/bin/crepe-diagrams.

Environment variables:
  CREPE_DRAWIO_PATH — path to draw.io executable (auto-detected if absent)
"""

from __future__ import annotations

import os
from typing import Annotated, Any, Literal

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from pydantic import Field

from crepe_mcp.drawio import export_drawio
from crepe_mcp.drawio_edit import Cell, edit_cells, list_cells, write_checked
from crepe_mcp.flow import agent_errors
from crepe_mcp.linter import lint_drawio_file
from crepe_mcp.runner import run_server

DIAGRAMS_INSTRUCTIONS = """\
CREPE Diagrams Engine Guidelines:
1. build(path, xml=...) writes a new .drawio file; it needs the base cells <mxCell id="0"/> and
   <mxCell id="1" parent="0"/>. build(path, cells=[...]) adds, changes or deletes single cells.
2. compile(path, output_path) checks the file and exports PNG, SVG, PDF or JPG.
3. diagrams(path) shows pages, cells and problems; a folder path lists its .drawio files.
"""

mcp = FastMCP("crepe-diagrams", instructions=DIAGRAMS_INSTRUCTIONS)


@mcp.prompt("drawio_diagram")
def drawio_diagram_prompt(
    system_name: str,
    diagram_type: str = "architecture",
) -> str:
    """Template for designing and exporting a Draw.io architecture or flow diagram."""
    return (
        f"You are creating a Draw.io {diagram_type} diagram for '{system_name}'.\n\n"
        "Guidelines:\n"
        "1. Structure XML with <mxfile><diagram name='Page-1'><mxGraphModel>"
        "<root><mxCell id='0'/><mxCell id='1' parent='0'/>...\n"
        "2. Add nodes with clear labels, shapes, and connection edges.\n"
        "3. Write it with build(path, xml=...), which checks it first.\n"
        "4. Export to PNG for slides with compile(path, output_path=..., transparent=true, scale=2.0)."
    )


@mcp.tool
@agent_errors
def build(
    path: Annotated[str, Field(description="Absolute .drawio file.")],
    xml: Annotated[str | None, Field(description="Whole file, to create or replace it.")] = None,
    cells: Annotated[list[Cell] | None, Field(description="Cells to add, change or delete.")] = None,
    page: Annotated[int, Field(ge=1, description="Page the cells belong to.")] = 1,
    overwrite: bool = False,
) -> dict[str, Any]:
    """Create a draw.io diagram from XML, or edit its cells. The file is checked before it is written."""
    if (xml is None) == (cells is None):
        raise ToolError("Pass exactly one of xml or cells.")
    if xml is None:
        return write_checked(path, edit_cells(path, cells or [], page))
    if os.path.exists(path) and not overwrite:
        raise ToolError(f"{path} exists: use cells to change it, or overwrite=true to replace it.")
    return write_checked(path, xml)


@mcp.tool(name="compile")
@agent_errors
def compile_tool(
    path: str,
    output_path: Annotated[str, Field(description="Absolute file to write.")],
    format: Literal["png", "svg", "pdf", "jpg", "html", "xml"] = "png",
    page: int = 1,
    all_pages: bool = False,
    transparent: bool = True,
    scale: float = 1.0,
    border: int = 0,
    embed_diagram: bool = False,
) -> dict[str, Any]:
    """Check a diagram and export it."""
    report = lint_drawio_file(path).to_dict()
    if not report["valid"]:
        raise ToolError(f"Not exported, fix these with build first: {report['issues']}")
    return export_drawio(path, output_path, format, page, all_pages, transparent, scale, border, embed_diagram)


@mcp.tool
@agent_errors
def diagrams(
    path: Annotated[str, Field(description="Absolute .drawio file, or a folder to list.")],
) -> dict[str, Any]:
    """Inspect a diagram (pages, cells, problems) or list the diagrams of a folder."""
    if os.path.isdir(path):
        found = sorted(n for n in os.listdir(path) if n.endswith((".drawio", ".xml")))
        return {"folder": path, "diagrams": found}
    report = lint_drawio_file(path).to_dict()
    try:
        report["cells"] = list_cells(path)
    except (ValueError, OSError) as exc:
        report["cells_error"] = str(exc)
    return report


def main() -> None:
    """Console-script entrypoint for the standalone crepe-diagrams server."""
    run_server(mcp)


if __name__ == "__main__":
    main()
