---
name: crepe
description: Build slide decks (PDF, PPTX), A4 reports (PDF, DOCX), Excel workbooks and draw.io figures, search papers and the web, and read existing PDF/DOCX/Markdown files, with the CREPE MCP tools. Use for any deck, report, workbook, diagram, literature search or file to read.
license: MIT
compatibility: Needs the crepe-* MCP servers (run install.py --install in the crepe-mcp repo). PDF output needs pandoc and lualatex; PPTX/DOCX previews need LibreOffice; reading non-PDF files needs pandoc; diagrams need draw.io; web fetching uses Chromium.
metadata:
  author: Mario Antunes
  version: "0.5.0"
---

# crepe

CREPE is six MCP servers, one per domain, with two or three tools each: one call does a whole step, so send everything in one call. Paths below are relative to this skill's folder.

## Steps

1. Route by the input first: a **local file** (an absolute path or a `file://` URL: PDF, DOCX, Markdown, ...) is always read with `crepe-reader`, starting with `load`. Never use `pdftotext`, `cat` or web fetching on it. `fetch` reads **http(s) HTML pages** and Wikipedia only. A PDF at a web URL: download it with `curl -L -o /tmp/doc.pdf URL`, then `load` that path.
2. Pick the task in the table and read only its reference file (it starts with a `Read when:` line).
3. Make sure the server's tools are available. If they are not listed, the server is disabled: enable it (Goose: `manage_extensions`, action `enable`, the server name) or search the tool by name if your host defers tool schemas. Still missing: read `references/troubleshooting.md`.
4. Several servers have a `build` and a `compile` tool: use the one of the server in the table.
5. Write compiled files where the user asked (absolute path).

## Tasks

| Task | Server | Tools | Reference |
|------|--------|-------|-----------|
| Slide deck | `crepe-presentations` | `build`, `compile`, `presentations` | `references/presentations.md` |
| A4 report or paper | `crepe-documents` | `build`, `compile`, `documents` | `references/documents.md` |
| draw.io figure | `crepe-diagrams` | `build` (or `scripts/dg.py`), `compile`, `diagrams` | `references/diagrams.md` |
| Papers, web pages, Wikipedia (not local files) | `crepe-research` | `search`, `fetch` | `references/research.md` |
| Read, review or cite a local file, or a downloaded PDF | `crepe-reader` | `load`, `read`, `unload` | `references/reader.md` |
| Excel workbook | `crepe-spreadsheets` | `build`, `spreadsheets` | `references/spreadsheets.md` |

## Rules

- Slide and document text is Pandoc Markdown only. No raw LaTeX (`\includegraphics`, `\begin{center}`, `\textbf`): it vanishes in PPTX and DOCX.
- Every image and output path is absolute, and the image exists before you compile.
- Decks and documents live in the server's memory under an id. A restarted server forgets them: keep the source with `presentations` or `documents`, action `export`, when the work is long.
- Look at rendered PNGs only if you can see images; otherwise trust a clean lint and a successful compile.
- API keys are never typed into a chat or a config. The `web` source of `search` needs `CREPE_TAVILY_API_KEY` in the user's `.env`; without it the reply lists it under `problems`, so report that and use another source.

## Scripts

`scripts/dg.py` builds `.drawio` figures from a JSON spec or from Python (see `references/diagrams.md`).
