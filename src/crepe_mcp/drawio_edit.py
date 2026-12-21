"""Writing and editing draw.io files: cells are added, changed or deleted, and the result is checked first."""

from __future__ import annotations

import os
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from crepe_mcp import linter
from crepe_mcp.drawio import read_drawio_bytes

WRAPPERS = ("object", "UserObject")  # a cell with custom data is wrapped; its label and id are on the wrapper


class Cell(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(description="Cell id; an unknown id adds the cell.")
    value: str | None = Field(None, description="Label.")
    style: str | None = None
    x: float | None = None
    y: float | None = None
    width: float | None = None
    height: float | None = None
    source: str | None = Field(None, description="Edge start cell id.")
    target: str | None = Field(None, description="Edge end cell id.")
    parent: str | None = None
    delete: bool = False


def _parse(data: bytes) -> ET.Element:
    if b"<!DOCTYPE" in data or b"<!ENTITY" in data:
        raise ValueError("draw.io files hold no DOCTYPE or entities")
    try:
        return ET.fromstring(data)
    except ET.ParseError as exc:
        raise ValueError(f"not valid XML: {exc}") from exc


def _cells_root(tree: ET.Element, page: int) -> ET.Element:
    if tree.tag == "mxGraphModel":
        model = tree if page == 1 else None
    else:
        pages = tree.findall("diagram")
        if page > len(pages):
            raise ValueError(f"the file has {len(pages)} page(s), not {page}")
        model = pages[page - 1].find("mxGraphModel")
    root = model.find("root") if model is not None else None
    if root is None:
        raise ValueError(
            "this page is compressed or has no cells: rewrite the file with build(xml=..., overwrite=true)"
        )
    return root


def _mx(element: ET.Element) -> ET.Element:
    inner = element.find("mxCell") if element.tag in WRAPPERS else element
    return element if inner is None else inner


def _set_geometry(element: ET.Element, cell: Cell) -> None:
    given = {name: getattr(cell, name) for name in ("x", "y", "width", "height")}
    if all(v is None for v in given.values()):
        return
    geometry = element.find("mxGeometry")
    if geometry is None:
        geometry = ET.SubElement(element, "mxGeometry", {"as": "geometry"})
    for name, value in given.items():
        if value is not None:
            geometry.set(name, f"{value:g}")


def _add(root: ET.Element, cell: Cell) -> None:
    element = ET.SubElement(root, "mxCell", {"id": cell.id, "parent": cell.parent or "1"})
    element.set("value", cell.value or "")
    if cell.source or cell.target:
        element.set("edge", "1")
        element.set("style", cell.style or "edgeStyle=orthogonalEdgeStyle;html=1;")
        for name in ("source", "target"):
            if getattr(cell, name):
                element.set(name, getattr(cell, name))
        ET.SubElement(element, "mxGeometry", {"relative": "1", "as": "geometry"})
        return
    if cell.x is None or cell.y is None:
        raise ValueError(f"new cell {cell.id!r} needs x and y (a box) or source and target (an edge)")
    element.set("vertex", "1")
    element.set("style", cell.style or "rounded=1;whiteSpace=wrap;html=1;")
    size = {"width": cell.width or 120, "height": cell.height or 60}
    _set_geometry(element, cell.model_copy(update=size))


def _remove(root: ET.Element, cell_id: str) -> None:
    """Delete a cell, the cells inside it and the edges that end on it."""
    gone = {cell_id}
    while True:
        more = {
            e.get("id", "")
            for e in root
            if e.get("id") not in gone and {_mx(e).get(n) for n in ("parent", "source", "target")} & gone
        }
        if not more:
            break
        gone |= more
    for element in [e for e in root if e.get("id") in gone]:
        root.remove(element)


def edit_cells(path: str, cells: list[Cell], page: int) -> str:
    """The XML of the file with the cell edits applied."""
    tree = _parse(read_drawio_bytes(path))
    root = _cells_root(tree, page)
    for cell in cells:
        element = next((e for e in root if e.get("id") == cell.id), None)
        if cell.delete:
            if element is None or cell.id in ("0", "1"):
                raise ValueError(f"there is no cell {cell.id!r} to delete")
            _remove(root, cell.id)
        elif element is None:
            _add(root, cell)
        else:
            if cell.value is not None:
                element.set("label" if element.tag in WRAPPERS else "value", cell.value)
            inner = _mx(element)
            for name in ("style", "source", "target", "parent"):
                if getattr(cell, name) is not None:
                    inner.set(name, getattr(cell, name))
            _set_geometry(inner, cell)
    return ET.tostring(tree, encoding="unicode")


def list_cells(path: str) -> list[dict[str, Any]]:
    """Id, label, place and ends of the cells of every page."""
    tree = _parse(read_drawio_bytes(path))
    count = 1 if tree.tag == "mxGraphModel" else len(tree.findall("diagram"))
    found: list[dict[str, Any]] = []
    for page in range(1, count + 1):
        for element in _cells_root(tree, page):
            inner = _mx(element)
            if element.get("id") in ("0", "1"):
                continue
            entry: dict[str, Any] = {"page": page, "id": element.get("id")}
            entry["value"] = element.get("label") or element.get("value") or ""
            for name in ("source", "target"):
                if inner.get(name):
                    entry[name] = inner.get(name)
            geometry = inner.find("mxGeometry")
            if geometry is not None and inner.get("vertex"):
                entry.update({n: geometry.get(n) for n in ("x", "y", "width", "height") if geometry.get(n)})
            found.append(entry)
    return found


def write_checked(path: str, xml: str) -> dict[str, Any]:
    """Write the file only when it passes the diagram check; the old file stays otherwise."""
    target = Path(path)
    if not target.is_absolute() or target.suffix.lower() not in (".drawio", ".xml"):
        raise ValueError("path must be an absolute .drawio or .xml file")
    _parse(xml.encode())
    target.parent.mkdir(parents=True, exist_ok=True)
    handle, name = tempfile.mkstemp(suffix=".drawio", dir=target.parent)
    temporary = Path(name)
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            stream.write(xml)
        report = linter.lint_drawio_file(name).to_dict()
        if not report["valid"]:
            raise ValueError(f"not written, the diagram has problems: {report['issues']}")
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)
    return {"path": str(target), "page_count": report["page_count"], "next": "compile(path, output_path=...)"}
