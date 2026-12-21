"""CREPE — Documents sub-server: build, compile, documents.

The served tools are at the end of the file. The single operations behind them are on `ops`, which is not
served.

Run as a standalone MCP server with venv/bin/crepe-documents.
"""

from __future__ import annotations

import os
from typing import Annotated, Any, Literal

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from pydantic import BaseModel, ConfigDict, Field

from crepe_mcp import doc_compiler as _doc_compiler
from crepe_mcp import doc_exporter as _doc_exporter
from crepe_mcp import doc_store as _doc_store
from crepe_mcp import linter as _linter
from crepe_mcp.flow import apply_edits, confirmed, done, need
from crepe_mcp.runner import run_server

DOCUMENT_INSTRUCTIONS = """\
CREPE Documents Engine Guidelines:
1. build(edits=[...]) without document_id creates a document; pass the returned id to add to it. Send all
   chapters and sections in one call.
2. Content is Pandoc Markdown only: no raw LaTeX environments; images as ![caption](/absolute/path.png).
3. compile(document_id, output_path=...) checks the content, then writes PDF or DOCX; previews=true renders pages.
4. documents() lists; documents(document_id) shows the outline.
"""

mcp = FastMCP("crepe-documents", instructions=DOCUMENT_INSTRUCTIONS)
# The single operations behind the tools; not served. Tests call them directly.
ops = FastMCP("crepe-documents-ops")


@mcp.resource("document://{document_id}/source")
def get_document_markdown_resource(document_id: str) -> str:
    """Return the live Pandoc Markdown source for the specified document."""
    doc = _doc_store.get_document(document_id)
    with doc.lock:
        return _doc_compiler.build_document_markdown(doc)


@mcp.resource("document://{document_id}/config")
def get_document_config_resource(document_id: str) -> str:
    """Return the live YAML configuration for the specified document."""
    doc = _doc_store.get_document(document_id)
    with doc.lock:
        return _doc_compiler.build_doc_config_yaml(doc)


@mcp.prompt("technical_report")
def technical_report_prompt(
    title: str,
    topic: str,
    chapter_count: int = 4,
) -> str:
    """Template for drafting a structured technical report or article with CREPE."""
    return (
        f"You are writing a technical report titled '{title}' on the topic '{topic}' with {chapter_count} chapters.\n\n"
        "Instructions:\n"
        "1. Create the document with one build() call: meta and edits for every chapter and section.\n"
        "2. Format text with Pandoc Markdown, pipe tables, equations ($$...$$) and figures.\n"
        "3. Write it with compile(document_id, output_path=..., previews=true); fix what it reports with build()."
    )


@ops.tool
def create_document(
    title: str = "Untitled Document",
    subtitle: str = "",
    author: str = "Mário Antunes",
    institute: str = "Universidade de Aveiro",
    date: str = "2026",
    abstract: str = "",
    paper_size: str = "a4paper",
    margin: str = "2.5cm",
    font_size: str = "11pt",
    toc: bool = True,
    number_sections: bool = True,
) -> dict:
    """Create a new A4 document project (report/article/paper)."""
    doc = _doc_store.new_document(
        title=title,
        subtitle=subtitle,
        author=author,
        institute=institute,
        date=date,
        abstract=abstract,
        paper_size=paper_size,
        margin=margin,
        font_size=font_size,
        toc=toc,
        number_sections=number_sections,
    )
    return {"document_id": doc.id, "metadata": vars(doc.metadata)}


@ops.tool
def get_document(document_id: str) -> dict:
    """Get metadata, chapter/section hierarchy, and artifact paths of a document."""
    try:
        doc = _doc_store.get_document(document_id)
    except ValueError as exc:
        return {"success": False, "error": str(exc)}

    with doc.lock:
        chapters_summary = [
            {
                "index": i,
                "id": ch.id,
                "title": ch.title,
                "section_count": len(ch.sections),
                "sections": [{"index": sj, "title": s.title, "level": s.level} for sj, s in enumerate(ch.sections)],
            }
            for i, ch in enumerate(doc.chapters)
        ]
        artifact_keys = list(doc.artifacts.keys())
        meta = dict(vars(doc.metadata))
        chapter_count = len(doc.chapters)
    return {
        "document_id": document_id,
        "metadata": meta,
        "chapter_count": chapter_count,
        "chapters": chapters_summary,
        "artifacts": artifact_keys,
    }


@ops.tool
def set_chapter(
    document_id: str,
    chapter_index: int,
    title: str,
    intro: str = "",
) -> dict:
    """Add or replace a top-level Chapter (# Chapter Title) in an A4 document.

    `intro` is Pandoc Markdown. Always use standard Markdown image tags `![](path)`
    instead of raw LaTeX `\\includegraphics` to guarantee compatibility across PDF and DOCX outputs.
    """
    try:
        doc = _doc_store.get_document(document_id)
        ch, action, actual_idx, warnings = _doc_store.set_chapter(doc, chapter_index, title, intro)
    except ValueError as exc:
        return {"success": False, "error": str(exc)}

    res = {
        "success": True,
        "document_id": document_id,
        "action": action,
        "chapter_index": actual_idx,
        "chapter_id": ch.id,
        "title": ch.title,
    }
    if warnings:
        res["warnings"] = warnings
    return res


@ops.tool
def set_section(
    document_id: str,
    chapter_index: int,
    section_index: int,
    title: str,
    content: str,
    level: int = 2,
) -> dict:
    """Add or replace a section (level 2: ## or level 3: ###) within a document chapter.

    `content` is Pandoc Markdown. Always use standard Markdown image tags `![](path)`
    instead of raw LaTeX `\\includegraphics` to guarantee compatibility across PDF and DOCX outputs.
    """
    try:
        doc = _doc_store.get_document(document_id)
        sec, action, actual_idx, warnings = _doc_store.set_section(
            doc, chapter_index, section_index, title, content, level=level
        )
    except (ValueError, IndexError) as exc:
        return {"success": False, "error": str(exc)}

    res = {
        "success": True,
        "document_id": document_id,
        "chapter_index": chapter_index,
        "action": action,
        "section_index": actual_idx,
        "section_id": sec.id,
        "title": sec.title,
    }
    if warnings:
        res["warnings"] = warnings
    return res


@ops.tool
def delete_chapter(document_id: str, chapter_index: int) -> dict:
    """Remove a chapter and its sections from an A4 document."""
    try:
        doc = _doc_store.get_document(document_id)
        ch = _doc_store.delete_chapter(doc, chapter_index)
    except (ValueError, IndexError) as exc:
        return {"success": False, "error": str(exc)}

    return {
        "success": True,
        "document_id": document_id,
        "deleted_chapter_id": ch.id,
        "deleted_title": ch.title,
        "chapter_count": len(doc.chapters),
    }


@ops.tool
def update_document_metadata(
    document_id: str,
    title: str | None = None,
    subtitle: str | None = None,
    author: str | None = None,
    institute: str | None = None,
    date: str | None = None,
    abstract: str | None = None,
    paper_size: str | None = None,
    margin: str | None = None,
    font_size: str | None = None,
    toc: bool | None = None,
    number_sections: bool | None = None,
) -> dict:
    """Update metadata settings on an existing document."""
    try:
        doc = _doc_store.get_document(document_id)
        meta = _doc_store.update_document_metadata(
            doc,
            title=title,
            subtitle=subtitle,
            author=author,
            institute=institute,
            date=date,
            abstract=abstract,
            paper_size=paper_size,
            margin=margin,
            font_size=font_size,
            toc=toc,
            number_sections=number_sections,
        )
    except ValueError as exc:
        return {"success": False, "error": str(exc)}

    return {"success": True, "document_id": document_id, "metadata": vars(meta)}


@ops.tool
def export_document_source(document_id: str, output_path: str | None = None) -> dict:
    """Export the assembled document Markdown source string."""
    try:
        doc = _doc_store.get_document(document_id)
    except ValueError as exc:
        return {"success": False, "error": str(exc)}

    with doc.lock:
        markdown = _doc_store.build_document_markdown(doc)
    res = {"success": True, "document_id": document_id, "markdown": markdown}
    if output_path:
        if not os.path.isabs(output_path):
            return {"success": False, "error": f"output_path must be absolute, got {output_path!r}"}
        out_dir = os.path.dirname(output_path)
        if out_dir:
            os.makedirs(out_dir, exist_ok=True)
        with open(output_path, "w", encoding="utf-8") as f:
            f.write(markdown)
        res["output_path"] = output_path
    return res


@ops.tool
def list_documents() -> dict:
    """List every document currently in memory."""
    docs = []
    for d in _doc_store.list_documents():
        with d.lock:
            docs.append(
                {
                    "document_id": d.id,
                    "title": d.metadata.title,
                    "chapter_count": len(d.chapters),
                    "artifacts": list(d.artifacts.keys()),
                }
            )
    return {"documents": docs}


@ops.tool
def compile_document(
    document_id: str,
    output_path: str,
    output_format: str,
    reference_doc: str | None = None,
) -> dict:
    """Compile an A4 document project to PDF (via Pandoc/lualatex) or Word .docx
    (with optional reference_doc template).
    """
    if output_format not in ("pdf", "docx"):
        return {"success": False, "error": f"output_format must be 'pdf' or 'docx', got {output_format!r}"}
    if not os.path.isabs(output_path):
        return {"success": False, "error": f"output_path must be absolute, got {output_path!r}"}

    try:
        doc = _doc_store.get_document(document_id)
    except ValueError as exc:
        return {"success": False, "error": str(exc)}

    try:
        if output_format == "pdf":
            _doc_compiler.compile_document_to_pdf(doc, output_path)
        else:
            _doc_compiler.compile_document_to_docx(doc, output_path, reference_doc=reference_doc)
    except _doc_compiler.DocCompileError as exc:
        return {"success": False, "error": str(exc)}

    if not os.path.isfile(output_path):
        return {"success": False, "error": "Output document was not created by Pandoc."}

    with doc.lock:
        doc.artifacts[output_format] = output_path
    return {
        "success": True,
        "document_id": document_id,
        "output_format": output_format,
        "output_path": output_path,
        "size_bytes": os.path.getsize(output_path),
    }


@ops.tool
def render_document_as_pngs(
    document_id: str,
    output_format: str,
    output_dir: str | None = None,
    dpi: int = 150,
) -> dict:
    """Render every page of a compiled document artifact (pdf or docx) to a numbered PNG sequence for visual check."""
    if output_format not in ("pdf", "docx"):
        return {"success": False, "error": f"output_format must be 'pdf' or 'docx', got {output_format!r}"}

    try:
        doc = _doc_store.get_document(document_id)
    except ValueError as exc:
        return {"success": False, "error": str(exc)}

    with doc.lock:
        artifact_path = doc.artifacts.get(output_format)
    if not artifact_path or not os.path.isfile(artifact_path):
        return {
            "success": False,
            "error": (
                f"No compiled '{output_format}' artifact found for {document_id!r}. Compile it in that format first."
            ),
        }

    if output_dir is None:
        output_dir = artifact_path + ".pages"

    try:
        png_files, converter = _doc_exporter.render_document_as_pngs(artifact_path, output_dir, dpi=dpi)
    except Exception as exc:
        return {"success": False, "error": f"Document page rendering failed: {exc}"}

    return {
        "success": True,
        "document_id": document_id,
        "output_format": output_format,
        "png_dir": output_dir,
        "png_files": png_files,
        "page_count": len(png_files),
        "converter": converter,
    }


@ops.tool
def cleanup_document(document_id: str) -> dict:
    """Purge document state and remove workdir from disk."""
    try:
        _doc_store.delete_document(document_id)
    except ValueError as exc:
        return {"success": False, "error": str(exc)}
    return {"success": True, "document_id": document_id}


@ops.tool
def lint_document(
    document_id: str,
    chapter_index: int | None = None,
) -> dict:
    """Validate document chapter/section content without compiling. Call before compile_document.

    Checks for forbidden LaTeX, broken image paths, and pandoc parse errors.
    chapter_index: if given, checks only that chapter; otherwise checks all.
    Returns {valid, chapter_count, issues: [{type, message, line, chapter_index, section_index}]}.
    """
    try:
        doc = _doc_store.get_document(document_id)
    except ValueError as exc:
        return {"success": False, "error": str(exc)}

    report = _linter.lint_document_content(doc, chapter_index=chapter_index)
    result = report.to_dict()
    result["document_id"] = document_id
    result["chapter_count"] = len(doc.chapters)
    return result


# --- the served tools ---


class Meta(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str | None = None
    subtitle: str | None = None
    author: str | None = None
    institute: str | None = None
    date: str | None = None
    abstract: str | None = None
    paper_size: str | None = None
    margin: str | None = None
    font_size: str | None = None
    toc: bool | None = None
    number_sections: bool | None = None


class Edit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    chapter: int = Field(description="Chapter index, from 0; the next free index appends.")
    section: int | None = Field(None, description="Section index inside the chapter; omit to edit the chapter itself.")
    title: str | None = None
    content: str | None = Field(None, description="Pandoc Markdown: chapter introduction or section text.")
    level: int = 2
    delete: bool = Field(False, description="Delete the chapter.")


def _check_edit(number: int, edit: Edit) -> None:
    if edit.delete and edit.section is not None:
        raise ToolError(f"Edit {number}: only chapters can be deleted, omit section.")
    if not edit.delete and edit.title is None:
        raise ToolError(f"Edit {number}: title is required.")
    if edit.section is not None and edit.content is None:
        raise ToolError(f"Edit {number}: a section needs content.")


@mcp.tool
def build(
    document_id: Annotated[str | None, Field(description="Omit to create a document.")] = None,
    meta: Annotated[Meta | None, Field(description="Title, author and layout.")] = None,
    edits: Annotated[list[Edit] | None, Field(description="Chapters and sections, in order.")] = None,
) -> dict[str, Any]:
    """Create or change a document: metadata, chapters and sections, all in one call."""
    for number, edit in enumerate(edits or []):
        _check_edit(number, edit)
    given = meta.model_dump(exclude_none=True) if meta else {}
    key: str = document_id or create_document(**given)["document_id"]
    if document_id is not None and given:
        done(update_document_metadata(key, **given))

    def apply(edit: Edit) -> dict[str, Any]:
        if edit.delete:
            return delete_chapter(key, edit.chapter)
        if edit.section is None:
            return set_chapter(key, edit.chapter, edit.title or "", edit.content or "")
        return set_section(key, edit.chapter, edit.section, edit.title or "", edit.content or "", edit.level)

    results = apply_edits(edits or [], apply)
    reply: dict[str, Any] = {"document_id": key, "applied": len(results)}
    reply["chapters"] = done(get_document(key))["chapters"]
    warnings = [w for result in results for w in result.get("warnings", [])]
    if warnings:
        reply["warnings"] = warnings
    reply["next"] = "compile(document_id, output_path=...)"
    return reply


@mcp.tool(name="compile")
def compile_tool(
    document_id: str,
    output_path: Annotated[str | None, Field(description="Absolute file to write; omit to only check.")] = None,
    format: Literal["pdf", "docx"] = "pdf",
    previews: Annotated[bool, Field(description="Also render the pages as PNG files.")] = False,
    reference_doc: str | None = None,
) -> dict[str, Any]:
    """Check a document and write it as PDF or DOCX. Content problems stop the build and are listed."""
    report = done(lint_document(document_id))
    if not report.get("valid", True):
        raise ToolError(f"Not compiled, fix these with build first: {report.get('issues')}")
    if output_path is None:
        return {"valid": True, "compiled": False}
    reply = done(compile_document(document_id, output_path, format, reference_doc))
    if previews:
        reply["previews"] = done(render_document_as_pngs(document_id, format))["png_files"]
    return reply


@mcp.tool
def documents(
    document_id: str | None = None,
    action: Annotated[
        Literal["list", "show", "export", "delete"] | None,
        Field(description="Default: list without an id, show with one. export = Markdown source."),
    ] = None,
    output_path: Annotated[str | None, Field(description="For export: absolute .md file.")] = None,
    confirm: bool = False,
) -> dict[str, Any]:
    """List, inspect, export or delete documents."""
    action = action or ("show" if document_id else "list")
    if action == "list":
        return list_documents()
    found: str = need(document_id, f"{action} needs document_id; documents() lists them.")
    if action == "show":
        return done(get_document(found))
    if action == "export":
        return done(export_document_source(found, output_path))
    confirmed(confirm, f"document {found}")
    return done(cleanup_document(found))


def main() -> None:
    """Console-script entrypoint for the standalone crepe-documents server."""
    run_server(mcp)


if __name__ == "__main__":
    main()
