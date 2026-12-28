"""CREPE — Presentations sub-server: build, compile, presentations.

Run as a standalone MCP server with venv/bin/crepe-presentations.

Environment variables (all CREPE_ prefixed):
  CREPE_LIBREOFFICE_PATH — path to soffice/libreoffice (for PPTX → PNG rendering)
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Annotated, Any, Literal

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from pydantic import BaseModel, ConfigDict, Field

from crepe_mcp import linter, store
from crepe_mcp.compiler import compile_to_pdf, compile_to_pptx
from crepe_mcp.exporter import render_pdf_to_pngs, render_pptx_to_pngs
from crepe_mcp.flow import agent_errors, apply_edits, confirmed, need
from crepe_mcp.renderer import build_config_yaml, build_slides_markdown, parse_slides_markdown
from crepe_mcp.runner import run_server

PRESENTATION_INSTRUCTIONS = """\
CREPE Presentations Engine Guidelines:
1. build(meta={title}, slides=[{title, content}, ...]) creates a deck; meta makes the title page. Send all slides
   in one call. Change a deck with build(presentation_id, edits=[{op, index, ...}]).
2. Content is Pandoc Markdown (--slide-level=2); columns use fenced divs (:::: {.columns}); no raw LaTeX;
   images as ![caption](/absolute/path.png). A section divider has content '# Section Title' only.
3. compile(presentation_id, output_path=...) checks the slides, then writes PDF or PPTX; previews=true renders them.
4. presentations() lists; presentations(presentation_id) shows the slide titles, slides=[0] their content.
"""

mcp = FastMCP("crepe-presentations", instructions=PRESENTATION_INSTRUCTIONS)


@mcp.resource("presentation://{presentation_id}/source")
def get_presentation_markdown_resource(presentation_id: str) -> str:
    """Return the live Pandoc Markdown source for the specified presentation."""
    pres = store.get_presentation(presentation_id)
    with pres.lock:
        return build_slides_markdown(pres)


@mcp.resource("presentation://{presentation_id}/config")
def get_presentation_config_resource(presentation_id: str) -> str:
    """Return the live YAML configuration for the specified presentation."""
    pres = store.get_presentation(presentation_id)
    with pres.lock:
        return build_config_yaml(pres)


@mcp.prompt("academic_presentation")
def academic_presentation_prompt(
    topic: str,
    audience: str = "Academic / Conference",
    slide_count: int = 10,
) -> str:
    """Template for drafting an academic or technical presentation deck with CREPE."""
    return (
        f"You are creating a {slide_count}-slide academic presentation about '{topic}' for a {audience} audience.\n\n"
        "Instructions:\n"
        "1. Create the deck with one build() call: meta and all the slides (Pandoc Markdown, equations as $...$).\n"
        "2. Use two-column layouts (:::: {.columns} ... ::::) to compare methods or show text beside a figure.\n"
        "3. Write it with compile(presentation_id, output_path=..., previews=true); fix what it reports with build()."
    )


def _describe(pres: store.Presentation) -> dict[str, Any]:
    """Metadata, slides (index, id, title and the start of the content) and the files written so far."""
    with pres.lock:
        slides = [
            {
                "index": index,
                "id": slide.id,
                "title": slide.title,
                "content_preview": slide.content[:200] + ("\u2026" if len(slide.content) > 200 else ""),
            }
            for index, slide in enumerate(pres.slides)
        ]
        return {
            "presentation_id": pres.id,
            "metadata": dict(vars(pres.metadata)),
            "slide_count": len(slides),
            "slides": slides,
            "artifacts": list(pres.artifacts),
        }


def _describe_slide(pres: store.Presentation, index: int) -> dict[str, Any]:
    slide = store.get_slide_by_index(pres, index)
    return {
        "success": True,
        "presentation_id": pres.id,
        "index": index,
        "id": slide.id,
        "title": slide.title,
        "content": slide.content,
    }


def _list() -> dict[str, Any]:
    presentations = []
    for pres in store.list_presentations():
        with pres.lock:
            presentations.append(
                {
                    "presentation_id": pres.id,
                    "title": pres.metadata.title,
                    "slide_count": len(pres.slides),
                    "artifacts": list(pres.artifacts),
                }
            )
    return {"presentations": presentations}


def _export_source(pres: store.Presentation, output_dir: str | None) -> dict[str, Any]:
    """The pandoc source (slides Markdown and config.yml), also written to output_dir when given."""
    with pres.lock:
        markdown, config = build_slides_markdown(pres), build_config_yaml(pres)
    reply = {"success": True, "presentation_id": pres.id, "markdown": markdown, "config_yaml": config}
    if output_dir is not None:
        folder = Path(output_dir)
        if not folder.is_absolute():
            raise ValueError(f"output_dir must be an absolute path, got {output_dir!r}")
        folder.mkdir(parents=True, exist_ok=True)
        slides_path, config_path = folder / "slides.md", folder / "config.yml"
        slides_path.write_text(markdown, encoding="utf-8")
        config_path.write_text(config, encoding="utf-8")
        reply |= {"slides_path": str(slides_path), "config_path": str(config_path)}
    return reply


def _source_text(markdown: str | None, source_path: str | None) -> str:
    """The Markdown given inline or as the path of a file."""
    if markdown is not None and source_path is None:
        return markdown
    if markdown is not None or source_path is None:
        raise ValueError("Pass exactly one of markdown or source_path.")
    path = Path(source_path)
    if not path.is_absolute():
        raise ValueError(f"source_path must be an absolute path, got {source_path!r}")
    if not path.is_file():
        raise ValueError(f"source_path not found: {source_path!r}")
    return path.read_text(encoding="utf-8")


def _render(output_path: str, format: str) -> list[str]:
    """PNG files of the slides of a compiled deck, in the folder '<output_path>.slides'."""
    folder = f"{output_path}.slides"
    try:
        return (
            render_pdf_to_pngs(output_path, folder) if format == "pdf" else render_pptx_to_pngs(output_path, folder)[0]
        )
    except Exception as error:
        raise RuntimeError(f"{output_path} was written, but its previews failed: {error}") from error


class Meta(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str | None = None
    subtitle: str | None = None
    author: str | None = None
    institute: str | None = None
    date: str | None = None


class NewSlide(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(description="Slide heading; empty only for a section divider.")
    content: str = Field(description="Pandoc Markdown body; '# Section Title' alone makes a section divider.")


class SlideEdit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    op: Literal["set", "insert", "delete", "move"]
    index: int = Field(description="Slide index, from 0.")
    title: str | None = Field(None, description="For set and insert.")
    content: str | None = Field(None, description="For set and insert.")
    to: int | None = Field(None, description="For move: the new index.")


def _check_edit(number: int, edit: SlideEdit) -> None:
    wanted = {"set": (), "insert": ("title", "content"), "delete": (), "move": ("to",)}[edit.op]
    missing = [name for name in wanted if getattr(edit, name) is None]
    if missing:
        raise ToolError(f"Edit {number} ({edit.op}) needs {', '.join(missing)}. Nothing was changed.")
    if edit.op == "set" and edit.title is None and edit.content is None:
        raise ToolError(f"Edit {number} (set) needs title or content. Nothing was changed.")


def _apply_edit(pres: store.Presentation, edit: SlideEdit) -> None:
    match edit.op:
        case "delete":
            store.delete_slide(pres, edit.index)
        case "move":
            store.move_slide(pres, edit.index, edit.to or 0)
        case "insert":
            store.insert_slide(pres, edit.index, edit.title or "", edit.content or "")
        case "set":
            store.upsert_slide(pres, edit.index, edit.title, edit.content)


@mcp.tool
@agent_errors
def build(
    presentation_id: Annotated[str | None, Field(description="Omit to create a presentation.")] = None,
    meta: Annotated[Meta | None, Field(description="Title and authors; they make the title page.")] = None,
    slides: Annotated[list[NewSlide] | None, Field(description="New slides, appended in order.")] = None,
    edits: Annotated[list[SlideEdit] | None, Field(description="In order; indexes shift.")] = None,
    markdown: Annotated[str | None, Field(description="Replace all slides with this Markdown source.")] = None,
    source_path: Annotated[str | None, Field(description="Replace all slides with this Markdown file.")] = None,
) -> dict[str, Any]:
    """Create or change a presentation in one call. The title page comes from meta: do not add a slide for it.
    Example: build(meta={"title": "T"}, slides=[{"title": "Aim", "content": "- one"}])."""
    for number, edit in enumerate(edits or []):
        _check_edit(number, edit)
    given = meta.model_dump(exclude_none=True) if meta else {}
    if presentation_id is None:
        pres = store.new_presentation(**{"title": "Untitled", **given})
    else:
        pres = store.get_presentation(presentation_id)
        store.update_metadata(pres, **given)
    if markdown is not None or source_path is not None:
        store.replace_all_slides(pres, parse_slides_markdown(_source_text(markdown, source_path)))
    apply_edits(edits or [], lambda edit: _apply_edit(pres, edit))
    for slide in slides or []:
        store.append_slide(pres, slide.title, slide.content)
    return {
        "presentation_id": pres.id,
        "applied": len(edits or []) + len(slides or []),
        "slides": _describe(pres)["slides"],
        "next": "compile(presentation_id, output_path=...)",
    }


@mcp.tool(name="compile")
@agent_errors
def compile_tool(
    presentation_id: str,
    output_path: Annotated[str | None, Field(description="Absolute file to write; omit to only check.")] = None,
    format: Literal["pdf", "pptx"] = "pdf",
    previews: Annotated[bool, Field(description="Also render the slides as PNG files.")] = False,
    theme: str = "moloch",
    highlight_style: str = "tango",
    reference_doc: str | None = None,
) -> dict[str, Any]:
    """Check a presentation and write it as PDF or PPTX. Content problems stop the build and are listed."""
    pres = store.get_presentation(presentation_id)
    report = linter.lint_presentation_content(pres).to_dict()
    if not report["valid"]:
        raise ToolError(f"Not compiled, fix these with build first: {report['issues']}")
    if output_path is None:
        return {"valid": True, "compiled": False}
    if format == "pdf":
        compile_to_pdf(pres, output_path, theme=theme, highlight_style=highlight_style)
    else:
        compile_to_pptx(pres, output_path, reference_doc=reference_doc)
    with pres.lock:
        pres.artifacts[format] = output_path
    reply: dict[str, Any] = {
        "success": True,
        "presentation_id": pres.id,
        "output_format": format,
        "output_path": output_path,
        "size_bytes": os.path.getsize(output_path),
    }
    if previews:
        reply["previews"] = _render(output_path, format)
    return reply


@mcp.tool
@agent_errors
def presentations(
    presentation_id: str | None = None,
    action: Annotated[
        Literal["list", "show", "export", "duplicate", "delete"] | None,
        Field(description="Default: list without an id, show with one. export = Markdown source and config."),
    ] = None,
    slides: Annotated[list[int] | None, Field(description="For show: also return these slides in full.")] = None,
    output_dir: Annotated[str | None, Field(description="For export: absolute folder.")] = None,
    confirm: bool = False,
) -> dict[str, Any]:
    """List, inspect, export, duplicate or delete presentations."""
    action = action or ("show" if presentation_id else "list")
    if action == "list":
        return _list()
    pres = store.get_presentation(need(presentation_id, f"{action} needs presentation_id; presentations() lists them."))
    if action == "show":
        reply = _describe(pres)
        if slides:
            reply["content"] = [_describe_slide(pres, index) for index in slides]
        return reply
    if action == "export":
        return _export_source(pres, output_dir)
    if action == "duplicate":
        copy = store.duplicate_presentation(pres.id)
        return {
            "success": True,
            "original_id": pres.id,
            "new_presentation_id": copy.id,
            "metadata": vars(copy.metadata),
            "slide_count": len(copy.slides),
        }
    confirmed(confirm, f"presentation {pres.id}")
    store.delete_presentation(pres.id)
    return {"success": True, "presentation_id": pres.id}


def main() -> None:
    """Console-script entrypoint for the standalone crepe-presentations server."""
    run_server(mcp)


if __name__ == "__main__":
    main()
