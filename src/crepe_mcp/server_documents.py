"""CREPE — Documents sub-server: build, compile, documents.

Run as a standalone MCP server with venv/bin/crepe-documents.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Annotated, Any, Literal

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from pydantic import BaseModel, ConfigDict, Field

from crepe_mcp import doc_store, linter
from crepe_mcp.compiler import compile_document_to_docx, compile_document_to_pdf
from crepe_mcp.exporter import render_document_as_pngs
from crepe_mcp.flow import agent_errors, apply_edits, confirmed, need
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


@mcp.resource("document://{document_id}/source")
def get_document_markdown_resource(document_id: str) -> str:
    """Return the live Pandoc Markdown source for the specified document."""
    doc = doc_store.get_document(document_id)
    with doc.lock:
        return doc_store.build_document_markdown(doc)


@mcp.resource("document://{document_id}/config")
def get_document_config_resource(document_id: str) -> str:
    """Return the live YAML configuration for the specified document."""
    doc = doc_store.get_document(document_id)
    with doc.lock:
        return doc_store.build_doc_config_yaml(doc)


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


def _describe(doc: doc_store.Document) -> dict[str, Any]:
    """Metadata, chapters with their sections, and the files written so far."""
    with doc.lock:
        chapters = [
            {
                "index": index,
                "id": chapter.id,
                "title": chapter.title,
                "section_count": len(chapter.sections),
                "sections": [
                    {"index": number, "title": section.title, "level": section.level}
                    for number, section in enumerate(chapter.sections)
                ],
            }
            for index, chapter in enumerate(doc.chapters)
        ]
        return {
            "document_id": doc.id,
            "metadata": dict(vars(doc.metadata)),
            "chapter_count": len(chapters),
            "chapters": chapters,
            "artifacts": list(doc.artifacts),
        }


def _list() -> dict[str, Any]:
    documents = []
    for doc in doc_store.list_documents():
        with doc.lock:
            documents.append(
                {
                    "document_id": doc.id,
                    "title": doc.metadata.title,
                    "chapter_count": len(doc.chapters),
                    "artifacts": list(doc.artifacts),
                }
            )
    return {"documents": documents}


def _export_source(doc: doc_store.Document, output_path: str | None) -> dict[str, Any]:
    """The assembled Markdown source, also written to output_path when given."""
    with doc.lock:
        markdown = doc_store.build_document_markdown(doc)
    reply = {"success": True, "document_id": doc.id, "markdown": markdown}
    if output_path:
        target = Path(output_path)
        if not target.is_absolute():
            raise ValueError(f"output_path must be absolute, got {output_path!r}")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(markdown, encoding="utf-8")
        reply["output_path"] = output_path
    return reply


def _render(output_path: str) -> list[str]:
    """PNG files of the pages of a compiled document, in the folder '<output_path>.pages'."""
    try:
        return render_document_as_pngs(output_path, f"{output_path}.pages")[0]
    except Exception as error:
        raise RuntimeError(f"{output_path} was written, but its previews failed: {error}") from error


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


def _apply_edit(doc: doc_store.Document, edit: Edit) -> None:
    title, content = edit.title or "", edit.content or ""
    if edit.delete:
        doc_store.delete_chapter(doc, edit.chapter)
    elif edit.section is None:
        doc_store.set_chapter(doc, edit.chapter, title, content)
    else:
        doc_store.set_section(doc, edit.chapter, edit.section, title, content, level=edit.level)


@mcp.tool
@agent_errors
def build(
    document_id: Annotated[str | None, Field(description="Omit to create a document.")] = None,
    meta: Annotated[Meta | None, Field(description="Title, author and layout.")] = None,
    edits: Annotated[list[Edit] | None, Field(description="Chapters and sections, in order.")] = None,
) -> dict[str, Any]:
    """Create or change a document: metadata, chapters and sections, all in one call."""
    for number, edit in enumerate(edits or []):
        _check_edit(number, edit)
    given = meta.model_dump(exclude_none=True) if meta else {}
    if document_id is None:
        doc = doc_store.new_document(**given)
    else:
        doc = doc_store.get_document(document_id)
        doc_store.update_document_metadata(doc, **given)
    apply_edits(edits or [], lambda edit: _apply_edit(doc, edit))
    return {
        "document_id": doc.id,
        "applied": len(edits or []),
        "chapters": _describe(doc)["chapters"],
        "next": "compile(document_id, output_path=...)",
    }


@mcp.tool(name="compile")
@agent_errors
def compile_tool(
    document_id: str,
    output_path: Annotated[str | None, Field(description="Absolute file to write; omit to only check.")] = None,
    format: Literal["pdf", "docx"] = "pdf",
    previews: Annotated[bool, Field(description="Also render the pages as PNG files.")] = False,
    reference_doc: str | None = None,
) -> dict[str, Any]:
    """Check a document and write it as PDF or DOCX. Content problems stop the build and are listed."""
    doc = doc_store.get_document(document_id)
    report = linter.lint_document_content(doc).to_dict()
    if not report["valid"]:
        raise ToolError(f"Not compiled, fix these with build first: {report['issues']}")
    if output_path is None:
        return {"valid": True, "compiled": False}
    if format == "pdf":
        compile_document_to_pdf(doc, output_path)
    else:
        compile_document_to_docx(doc, output_path, reference_doc=reference_doc)
    with doc.lock:
        doc.artifacts[format] = output_path
    reply: dict[str, Any] = {
        "success": True,
        "document_id": doc.id,
        "output_format": format,
        "output_path": output_path,
        "size_bytes": os.path.getsize(output_path),
    }
    if previews:
        reply["previews"] = _render(output_path)
    return reply


@mcp.tool
@agent_errors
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
        return _list()
    doc = doc_store.get_document(need(document_id, f"{action} needs document_id; documents() lists them."))
    if action == "show":
        return _describe(doc)
    if action == "export":
        return _export_source(doc, output_path)
    confirmed(confirm, f"document {doc.id}")
    doc_store.delete_document(doc.id)
    return {"success": True, "document_id": doc.id}


def main() -> None:
    """Console-script entrypoint for the standalone crepe-documents server."""
    run_server(mcp)


if __name__ == "__main__":
    main()
