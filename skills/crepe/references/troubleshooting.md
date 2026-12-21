Read when: a CREPE tool is missing, a compile fails, a call returns an error, or the user asks how CREPE is installed.

# Troubleshooting

## The tools are not there

CREPE is six MCP servers: `crepe-presentations`, `crepe-documents`, `crepe-research`, `crepe-spreadsheets`, `crepe-diagrams`, `crepe-reader`. Each runs from `<crepe-mcp repo>/venv/bin/<name>`.

- Goose gates them: only `crepe-research` is on by default, the rest are `enabled: false` with a description. Turn one on with `manage_extensions` (action `enable`).
- Hosts that run Goose through an ACP provider (`claude-acp`, `gemini-cli`, `cursor-agent`, `codex`) cannot reach `manage_extensions`, so disabled servers can never be switched on. The user must install with `./install.py --install --target goose --enable-all`. Those hosts defer tool schemas behind their own tool search, so search by tool name (for example `compile`).
- Not registered at all: the user runs `./install.py --install` in the crepe-mcp repo. Then restart the host.
- The server list is fixed: there is no all-in-one `crepe-mcp` server any more.

## Errors

| Symptom | Cause and fix |
|---------|---------------|
| `Edit N failed ... Edits 0..N-1 were applied` | Fix edit N and send only it and the later ones. |
| Unknown `presentation_id` / `document_id` | The server restarted and lost its memory. Rebuild from the exported source with `build(source_path=...)`, or create again. |
| `output_path must be an absolute path` | Give an absolute path. |
| `pandoc is not installed` / `lualatex is not installed` | PDF needs pandoc and TeX Live (lualatex). PPTX and DOCX need only pandoc. Tell the user; do not try to install. |
| Lint `forbidden_latex` | Replace the LaTeX with Markdown (see the table in `references/presentations.md`). |
| Lint `missing_image` | The path is wrong or relative. Create the file first, use an absolute path. |
| Lint `parse_error` with a line number | The line is relative to that slide or section. Check unbalanced fences (``` or `:::`) and unescaped `$`. |
| lualatex fails but lint passed | Read the first `!` line of the error: a missing package or font, or an unsupported character in the text. Remove the construct rather than adding LaTeX. |
| `previews` fail | PPTX/DOCX rendering has no LibreOffice. PDF rendering needs nothing extra. |
| `load` says `Pass the absolute path` / `outside the folders` | Give the absolute path; if `CREPE_READER_ROOTS` is set, the file must be inside one of those folders. |
| `load` says pandoc could not read the file | Wrong extension or a damaged file; for PDF no pandoc is needed. |
| Reader pages say `no text layer` | A scanned PDF: use `read(images=["page:<n>"])`; text cannot be extracted. |
| `compile` of a diagram fails | draw.io is not installed or `CREPE_DRAWIO_PATH` is wrong; or the file failed the check. |
| `search` lists `web` under `problems` | `CREPE_TAVILY_API_KEY` is missing from the `.env`. Report it; use other tools. |
| `fetch` warns about a browser | No Chromium at `CREPE_HEADLESS_BROWSER_PATH`: the text may lack JavaScript content. |

## Environment

Set by `./install.py --install`; keys are never written to client configs.

| Variable | Used by | Where it comes from |
|----------|---------|---------------------|
| `CREPE_TAVILY_API_KEY` | `search` (web) | `.env` file: `$CREPE_ENV_FILE`, else `~/.config/crepe-mcp/.env`, else `./.env` |
| `CREPE_SEMANTIC_SCHOLAR_API_KEY` | `search` (scholar, optional) | same `.env` |
| `CREPE_OPENALEX_API_KEY` | `search` (openalex, optional) | same `.env` |
| `CREPE_HEADLESS_BROWSER_PATH` | `fetch` | auto-detected Chromium |
| `CREPE_LIBREOFFICE_PATH` | PPTX/DOCX to PNG | auto-detected LibreOffice |
| `CREPE_DRAWIO_PATH` | diagram `compile` | auto-detected draw.io |
