"""Builds decks (Beamer PDF, PPTX) and documents (A4 PDF, DOCX) with pandoc."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

from crepe_mcp.doc_store import Document, build_document_markdown
from crepe_mcp.renderer import build_config_yaml, build_slides_markdown, has_sections
from crepe_mcp.store import Presentation

PDF_SECONDS = 120
OFFICE_SECONDS = 60


class CompileError(RuntimeError):
    """The file was not written; the message says why."""


def _run_pandoc(
    source: Path, output_path: str, options: list[str], *, reference_doc: str | None = None, timeout: int
) -> None:
    """Convert a source file, in its own folder; the suffix of the output (or an option) decides the format."""
    pdf = "--pdf-engine=lualatex" in options
    kind = "PDF" if pdf else Path(output_path).suffix.removeprefix(".").upper()
    if not os.path.isabs(output_path):
        raise CompileError(f"output_path must be an absolute path, got {output_path!r}")
    if shutil.which("pandoc") is None:
        raise CompileError("pandoc is not installed or not on PATH")
    if pdf and shutil.which("lualatex") is None:
        raise CompileError("lualatex is not installed or not on PATH (required for PDF output)")
    if reference_doc:
        if not os.path.isfile(reference_doc):
            raise CompileError(f"reference_doc not found: {reference_doc!r}")
        options = [*options, f"--reference-doc={reference_doc}"]
    os.makedirs(os.path.dirname(output_path), exist_ok=True)
    command = ["pandoc", "-s", *options, "-o", output_path, str(source)]
    try:
        result = subprocess.run(command, cwd=source.parent, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as error:
        raise CompileError(f"pandoc timed out after {timeout}s building {kind}") from error
    if result.returncode != 0:
        raise CompileError(f"pandoc failed building {kind}:\n{result.stderr.strip()}")
    if not os.path.isfile(output_path):
        raise CompileError("Output file was not created by pandoc.")


def _write_deck(presentation: Presentation, **style: str) -> tuple[Path, list[str], str]:
    """Write slides.md and config.yml; returns the slides file, the options every deck needs, and the Markdown.

    The lock is held while the sources are built, not while they are written, so that edits need not wait for the disk.
    """
    with presentation.lock:
        markdown, config = build_slides_markdown(presentation), build_config_yaml(presentation, **style)
    folder = Path(presentation.workdir)
    slides, metadata = folder / "slides.md", folder / "config.yml"
    slides.write_text(markdown, encoding="utf-8")
    metadata.write_text(config, encoding="utf-8")
    return slides, [f"--metadata-file={metadata}", "--slide-level=2"], markdown


def compile_to_pdf(
    presentation: Presentation, output_path: str, theme: str = "moloch", highlight_style: str = "tango"
) -> None:
    """Compile a presentation to a Beamer PDF using lualatex."""
    slides, options, markdown = _write_deck(presentation, theme=theme, highlight_style=highlight_style)
    options += ["-t", "beamer", "--pdf-engine=lualatex"]
    if has_sections(markdown):  # without sections Beamer's table of contents is a blank frame
        options += ["--toc", "--toc-depth=1"]
    _run_pandoc(slides, output_path, options, timeout=PDF_SECONDS)


def compile_to_pptx(presentation: Presentation, output_path: str, reference_doc: str | None = None) -> None:
    """Compile a presentation to PowerPoint. Its look comes from reference_doc (a .pptx template): pandoc ignores the
    Beamer theme and the highlight style there."""
    slides, options, _ = _write_deck(presentation)
    _run_pandoc(slides, output_path, options, reference_doc=reference_doc, timeout=OFFICE_SECONDS)


def _write_document(document: Document) -> tuple[Path, list[str]]:
    """Write document.md; returns it with the options that its metadata asks for."""
    with document.lock:
        markdown = build_document_markdown(document)
        wanted = {"--toc": document.metadata.toc, "--number-sections": document.metadata.number_sections}
    source = Path(document.workdir) / "document.md"
    source.write_text(markdown, encoding="utf-8")
    return source, [option for option, on in wanted.items() if on]


def compile_document_to_pdf(document: Document, output_path: str) -> None:
    """Compile a document to an A4 PDF using lualatex."""
    source, options = _write_document(document)
    _run_pandoc(source, output_path, [*options, "--pdf-engine=lualatex"], timeout=PDF_SECONDS)


def compile_document_to_docx(document: Document, output_path: str, reference_doc: str | None = None) -> None:
    """Compile a document to Word, optionally with the styles of reference_doc (a .docx template)."""
    source, options = _write_document(document)
    _run_pandoc(source, output_path, options, reference_doc=reference_doc, timeout=OFFICE_SECONDS)
