<p align="center">
  <img src="assets/logo.svg" width="128" height="128" alt="CREPE MCP Logo" />
</p>

# CREPE — Compile, Research, Export, Presentation Engine

CREPE is a specialized Model Context Protocol (MCP) server designed primarily for **[Goose](https://block.github.io/goose/)** (and fully compatible with other MCP-compliant agents such as Claude Desktop, Antigravity / AGY CLI, and Cursor). It equips AI agents with the tools to draft academic slide decks in Pandoc Markdown, compile publication-grade Beamer PDFs or PowerPoint decks, author multi-chapter A4 research reports, format multi-sheet Excel workbooks, validate and export Draw.io architecture diagrams, and conduct academic literature searches across Semantic Scholar, arXiv, Wikipedia, and the live web.

---

## How It Works

CREPE sits between your AI agent and your system's underlying compilation, rendering, and research tools, exposing stateful in-memory builder engines through standard MCP protocols:

```mermaid
flowchart TD
    subgraph ClientLayer["AI Agent Host"]
        Agent["Goose / AI Agent (MCP Client)"]
    end

    subgraph FastMCPLayer["CREPE Modular FastMCP 3.X Layer"]
        Pres["crepe-presentations<br/>(3 tools)"]
        Docs["crepe-documents<br/>(3 tools)"]
        Research["crepe-research<br/>(2 tools)"]
        Sheets["crepe-spreadsheets<br/>(2 tools)"]
        Diagrams["crepe-diagrams<br/>(3 tools)"]
    end

    subgraph SystemTools["System CLI Engines"]
        Pandoc["Pandoc + LuaLaTeX<br/>(PDF, PPTX, DOCX)"]
        LibreOffice["LibreOffice + PyMuPDF<br/>(PNG Slide Rasterization)"]
        Chromium["Headless Chromium<br/>(Dynamic Web Scraping)"]
        DrawioCLI["draw.io Desktop<br/>(Vector/PNG Export)"]
    end

    subgraph ExternalAPIs["External Research & Web APIs"]
        SemScholar["Semantic Scholar API<br/>(Literature & Citations)"]
        ArxivAPI["arXiv API<br/>(Preprints)"]
        TavilyAPI["Tavily Search API<br/>(Live Web Search)"]
        WikiAPI["Wikipedia REST API<br/>(Encyclopedic Knowledge)"]
    end

    subgraph PythonEngines["Internal Python Engines & Linters"]
        OpenPyXL["openpyxl Engine<br/>(Formatted Spreadsheets)"]
        Linters["In-Memory Linters<br/>(AST & Syntax Validation)"]
    end

    %% Client connections
    Agent --> Pres
    Agent --> Docs
    Agent --> Research
    Agent --> Sheets
    Agent --> Diagrams

    %% Sub-server specific connections
    Pres --> Linters
    Pres --> Pandoc
    Pres --> LibreOffice

    Docs --> Linters
    Docs --> Pandoc
    Docs --> LibreOffice

    Research --> SemScholar
    Research --> ArxivAPI
    Research --> TavilyAPI
    Research --> WikiAPI
    Research --> Chromium

    Sheets --> OpenPyXL

    Diagrams --> Linters
    Diagrams --> DrawioCLI

    %% Nord Theme High-Contrast Node Styling
    classDef client fill:#5E81AC,stroke:#ECEFF4,stroke-width:2px,color:#ECEFF4;
    classDef pres fill:#81A1C1,stroke:#2E3440,stroke-width:1.5px,color:#2E3440;
    classDef docs fill:#88C0D0,stroke:#2E3440,stroke-width:1.5px,color:#2E3440;
    classDef research fill:#8FBCBB,stroke:#2E3440,stroke-width:1.5px,color:#2E3440;
    classDef sheets fill:#A3BE8C,stroke:#2E3440,stroke-width:1.5px,color:#2E3440;
    classDef diagrams fill:#B48EAD,stroke:#2E3440,stroke-width:1.5px,color:#2E3440;
    classDef engine fill:#81A1C1,stroke:#2E3440,stroke-width:1.5px,color:#2E3440;
    classDef api fill:#A3BE8C,stroke:#2E3440,stroke-width:1.5px,color:#2E3440;
    classDef internal fill:#EBCB8B,stroke:#2E3440,stroke-width:1.5px,color:#2E3440;

    class Agent client;
    class Pres pres;
    class Docs docs;
    class Research research;
    class Sheets sheets;
    class Diagrams diagrams;
    class Pandoc,LibreOffice,Chromium,DrawioCLI engine;
    class SemScholar,ArxivAPI,TavilyAPI,WikiAPI api;
    class OpenPyXL,Linters internal;

    %% Major Subgraph Containers (Distinct Nord Backgrounds & Bold Accent Borders)
    style ClientLayer fill:#2E3440,stroke:#88C0D0,stroke-width:2px,color:#ECEFF4;
    style FastMCPLayer fill:#242933,stroke:#81A1C1,stroke-width:2px,color:#ECEFF4;
    style SystemTools fill:#2E3440,stroke:#5E81AC,stroke-width:2px,color:#ECEFF4;
    style ExternalAPIs fill:#2E3440,stroke:#A3BE8C,stroke-width:2px,color:#ECEFF4;
    style PythonEngines fill:#2E3440,stroke:#B48EAD,stroke-width:2px,color:#ECEFF4;

    %% Link Styling (Bright Frost Cyan)
    linkStyle default stroke:#88C0D0,stroke-width:1.6px;
```

---

## FastMCP Architecture

Built natively on **FastMCP** (3.x and 4.x are both supported; the dependency is
pinned `>=3.0,<5`), CREPE provides high-reliability agentic pair-authoring:

- **Modular Context Efficiency**: Six independent sub-servers allow agents to mount only the tools required for a specific task, keeping LLM context windows lean and focused.
- **Embedded Agent Instructions**: Initialization prompts inject strict Pandoc Markdown rules, preventing LaTeX syntax hallucinations and formatting errors.
- **One thing at a time**: work runs in the server's own process, without worker pools; only the sources of `search` are asked together. A lock per deck or document keeps calls sent in the same turn apart.
- **Live Inspectable Resources**: Real-time URIs (`presentation://{id}/source`, `document://{id}/config`) enable instant state inspection without tool-call overhead.
- **Scaffolding Prompts**: Standard prompt templates (`academic_presentation`, `technical_report`, `spreadsheet_model`, `drawio_diagram`) bootstrap complex project structures.

---

## Sub-Servers & Tools Overview (6 Servers, 16 Tools)

Each tool is one task, not one API method: a call takes everything the step needs (all slides, several items to read, several queries) and the reply says what to do next.

| Sub-server | Command Entry Point | Tools |
|:-----------|:--------------------|:------|
| **Presentations** | `venv/bin/crepe-presentations` | `build`, `compile`, `presentations` |
| **Documents** | `venv/bin/crepe-documents` | `build`, `compile`, `documents` |
| **Research** | `venv/bin/crepe-research` | `search`, `fetch` |
| **Spreadsheets** | `venv/bin/crepe-spreadsheets` | `build`, `spreadsheets` |
| **Diagrams** | `venv/bin/crepe-diagrams` | `build`, `compile`, `diagrams` |
| **Reader** | `venv/bin/crepe-reader` | `load`, `read`, `unload` |

- `build` creates (without an id) or changes: slides (`add`, `set`, `delete`, `move`), chapters and sections, workbook sheets and cells, or draw.io XML and single cells. Input is checked before it is applied or written.
- `compile` checks the content and stops on problems, then writes PDF, PPTX, DOCX or an image; `previews=true` renders the pages.
- `presentations`, `documents`, `spreadsheets`, `diagrams` list and inspect; deleting needs `confirm=true`.
- `search` asks Semantic Scholar, OpenAlex and arXiv at once (optionally Tavily web search and Wikipedia) and merges duplicates; a failing or slow source (over 90 s) is reported and the others still answer. `fetch` reads several pages or Wikipedia articles.

### Reader

Reads existing documents without any model, so an agent can work on a long file in small pieces. A file is read once into a store of pages, sections, paragraphs and numbered items (cached under the system temp folder, `CREPE_SCRATCH_BASE`).

- `load`: title, parts of a PDF bundle, outline with pages, ids of figures, tables, equations and references, tracked-change counts of a DOCX, warnings.
- `read`: pages, sections, items, search terms, page images and tracked changes, several at once; `save_to` also writes a Markdown copy or a page image. PDF equations come as text and image.
- `unload`: deletes the extracted text and the memory of what was sent.
- Formats: PDF through PyMuPDF; DOCX, ODT, RTF, EPUB, HTML, LaTeX, reStructuredText, Markdown, Org, Jupyter, PPTX, XLSX and CSV through pandoc. `CREPE_READER_ROOTS` can restrict the readable folders.

---

## Setup & Configuration

CREPE includes an automated installer script (`install.py`) that detects your system dependencies, registers extensions into Goose (and other agents), and configures environment variables.

### Automated Setup

```bash
# Standard installation for Goose and detected agents
./install.py --install

# Install specifically for Goose
./install.py --install --target goose

# Enable all 6 sub-servers up front — REQUIRED for ACP providers such as
# claude-acp, gemini-cli, cursor-agent or codex, which cannot reach Goose's
# Extension Manager to switch a disabled sub-server on. See "Sub-server
# enablement" below.
./install.py --install --target goose --enable-all

# Non-interactive installation with custom paths (API keys: see "API keys" below)
./install.py --install -y \
  --browser-path "/usr/bin/chromium"

# Uninstall CREPE from all agent configs and shell profiles
./install.py --uninstall
```

### CLI Options & Configuration Flags

| Flag | Argument | Default | Description |
|:-----|:---------|:--------|:------------|
| `--install` | — | True | Register CREPE MCP servers with client configurations |
| `--uninstall` | — | False | Remove CREPE MCP servers and clean up profile entries |
| `--target` | `goose` `claude` `agy` `all` | `all` | Specify which agent configurations to update |
| `--enable-all` | — | False | Goose only: register every sub-server as `enabled`. Use with ACP providers (`claude-acp`, `gemini-cli`, `cursor-agent`, `codex`) |
| `-y`, `--non-interactive` | — | False | Accept all defaults and flags without interactive prompts |
| `--browser-path` | `PATH` | auto | Absolute path to Chromium/Chrome binary for JS page rendering |
| `--libreoffice-path` | `PATH` | auto | Path to LibreOffice binary for PPTX slide rasterization |
| `--drawio-path` | `PATH` | auto | Path to draw.io desktop binary for diagram export |

### Resilient install

Re-running `install.py --install` is safe:

- Only the CREPE blocks of `~/.config/goose/config.yaml` are edited. Comments, key order and every other setting stay as they were. If the file has an unexpected layout the script verifies the edit and falls back to a full rewrite.
- A timestamped backup (`config.yaml.bak-YYYYMMDD-HHMMSS`, newest 5 kept) is written first, and the new file is swapped in atomically.
- An extension you already enabled or disabled keeps that state, and existing `envs` values (paths) are kept unless you pass a new value.
- The `crepe` agent skill is copied to `~/.agents/skills/crepe/` (see below). It replaces the old `~/.config/goose/CREPE_AGENTS.md` copy, which is removed.
- If a step fails the script prints which one and exits non-zero instead of reporting success.

### Agent skill

`skills/crepe/SKILL.md` is the agent usage guide, in the open [Agent Skills](https://agentskills.io) format: a short router (which server for which task, tool order, hard rules) plus one reference file per domain with the Markdown syntax, parameters, lint output and troubleshooting that used to live in `AGENTS.md`. `install.py --install` copies the skill folder (`SKILL.md`, `references/`, `scripts/`) to `~/.agents/skills/crepe/`. Goose lists installed skills in the agent prompt, so the agent learns about CREPE even while its extensions are still disabled.

### Sub-server enablement

`install.py --install` registers all six sub-servers but leaves only
**crepe-research** enabled. The other five are written with `enabled: false` plus a
`description` naming their tools and trigger, which Goose's Extension Manager reads
to switch them on when a task needs them. That keeps ~88% of CREPE's tool schema
(~4.6k tokens) out of the context window at session start.

**This gating does not work under ACP providers.** With `claude-acp`, `gemini-cli`,
`cursor-agent` or `codex`, Goose is not the agent — it delegates the loop to an
external tool and forwards its extensions over ACP. Only `type: mcp` extensions
survive that hop; the Extension Manager is `type: platform`, so the agent never sees
`manage_extensions` and can never enable a disabled sub-server.

Measured on Goose 1.49.0 with an identical "build a deck" prompt:

| Provider | Sub-servers | Outcome |
|:---------|:------------|:--------|
| `claude-acp` | 4 disabled | 9 fruitless tool searches, nothing produced |
| `claude-acp` | all enabled | 1 tool search, then the deck compiled |
| native (e.g. a custom OpenAI-compatible provider) | 4 disabled | agent called `manage_extensions`, enabled them, compiled |

So install with `--enable-all` whenever the active provider is ACP-based:

```bash
./install.py --install --target goose --enable-all
```

Nothing is lost. ACP hosts defer MCP tool *schemas* behind their own tool-search and
fetch them only on use, so the expensive part (~21 KB / ~5.2k tokens across the
tools) still stays out of context — the same saving, made by the host rather than by
Goose. Keep the default gated layout only for native Goose providers, where Goose
loads every enabled schema up front.

### Environment Variables

| Variable | Required For | Default / Auto-detection |
|:---------|:-------------|:-------------------------|
| `CREPE_TAVILY_API_KEY` | `web_search` tool | Read from the `.env` file (see below) |
| `CREPE_SEMANTIC_SCHOLAR_API_KEY` | `academic_search` rate limits | Optional, from the `.env` file (public tier used if unset) |
| `CREPE_OPENALEX_API_KEY` | `openalex_search` daily budget | Optional, from the `.env` file (without it the free budget is shared per IP address) |
| `CREPE_HEADLESS_BROWSER_PATH` | JavaScript-heavy `fetch_webpage` | Auto-detected from Chromium / Chrome / Brave |
| `CREPE_BROWSER_IDLE_TIMEOUT` | Freeing the idle `fetch_webpage` browser | `600` seconds; `0` keeps Chromium open until the server stops |
| `CREPE_LIBREOFFICE_PATH` | PPTX to PNG rendering | Auto-detected (`libreoffice` on PATH or Mac App) |
| `CREPE_DRAWIO_PATH` | Headless diagram export | Auto-detected (`drawio` / `draw.io` on PATH) |
| `CREPE_ENV_FILE` | Loading the API keys | Registered by setup when the key file exists (see below) |

### API keys

API keys are never written to client configs (Goose, Claude, AGY) or to the shell profile. Each server loads
them at start from the first existing file of: `$CREPE_ENV_FILE`, `~/.config/crepe-mcp/.env`, `./.env`.
Variables already present in the process environment win over the file. Start from [`.env.example`](.env.example)
and keep the file private (`chmod 600`; the servers warn otherwise). `./install.py --install` stores a key there for you,
taken from the environment or a hidden prompt, and never prints it. Setup writes to `$CREPE_ENV_FILE`, else
`~/.config/crepe-mcp/.env`, else an existing `<repo>/.env`, and registers that path as `CREPE_ENV_FILE` in each
client. Re-installing keeps the other `env` values already in a client config. The repository carries a pre-commit
and CI check that fails on a key-like literal.

On macOS, apps started from the Finder or Dock do not see the Homebrew or MacTeX folders, so each server appends
`/opt/homebrew/bin`, `/usr/local/bin` and `/Library/TeX/texbin` to its `PATH`.

---

## System Requirements

- **Python**: `>=3.12`
- **macOS (Homebrew)**: `brew install python pandoc` and `brew install --cask mactex-no-gui libreoffice drawio font-noto-sans brave-browser`
- **Pandoc**: `>=3.0` (required for markdown compilation to PDF, PPTX, DOCX)
- **LuaLaTeX / TeX Live**: `texlive-full` or MacTeX (required for PDF compilation)
- **LibreOffice**: (Optional / recommended) For rasterizing PPTX slides to PNG sequences
- **Draw.io Desktop**: (Optional / recommended) For headless `.drawio` diagram export

---

## Development

The servers run from `venv/bin/crepe-*`, so `./venv` is what the agents actually execute.

```bash
python3 -m venv venv
venv/bin/pip install --upgrade . --group test        # package + coverage (pip >= 25.1)
PYTHONPATH=src venv/bin/python -m unittest discover -s tests
pre-commit install                                   # hooks mirror CI
```

- ruff (`ruff check .` and `ruff format --check .`), basedpyright, vulture and pre-commit run from the system install; CI pins the same versions as `.github/workflows/main.yml`. Run `ruff format .` before committing.
- The sdist carries `install.py` and `skills/`, so an unpacked sdist installs the servers and the skill like a clone; the wheel holds only the Python package and the `crepe-*` commands.
- The pre-commit hook `venv matches CI` reinstalls the package into `./venv` (non-editable) before the checks, so the servers always run the code that passed them. Coverage has a floor that only goes up.
- `skills/crepe/` is the agent skill (Agent Skills format); `./install.py --install` copies it to `~/.agents/skills/crepe/` and `--uninstall` removes it. `tests/agent_prompts/run_goose.py` gives goose one task per server and checks the files and answers; run it after changing a tool or the skill. The repo's `.agents/` folder is local agent state (plans, local MCP configs) and is git-ignored.

---

## Documentation & References

- **[Online API Reference](https://mariolpantunes.github.io/crepe-mcp/)**: Complete auto-generated documentation built via `pdoc`.
- **[Agent skill](skills/crepe/SKILL.md)**: Syntax rules, tool order and troubleshooting for AI agents using CREPE tools.
- **[Citation Metadata (CITATION.cff)](CITATION.cff)**: Citation instructions for academic research using CREPE.

---

## Release notes

### Unreleased

- **Reader is faster**: tables are searched only on pages with a table caption, in one process; eight papers read in 12 s instead of 33 s, with the same result. Documents are read again once after the update.
- **`read` with `save_to`** answers the other targets of the call too; they were dropped without a word.
- **`build` edits keep what they do not name**: a new title no longer needs the content sent again, and no longer clears a chapter's introduction.
- **Section dividers** (`# Section Title` as the only content) need no slide title; `compile` refused them.
- **LibreOffice conversions wait for each other**: two started together could end without a file.
- **Internal**: the unserved `ops` servers, `doc_compiler`, `doc_exporter`, `inspect_drawio`, the worker processes, the ticket locks and `expected_slide_count` are removed; Python code that imported them must use the functions in `crepe_mcp.compiler`, `crepe_mcp.exporter` and the stores.

### 1.1.0

- **`search` keeps the answers it has**: one call takes at most 90 seconds; a slow source is named in `problems` with the queries it finished, and the answers of the others are returned. A source at its daily budget is not asked again in the same call.
- **Reader layouts**: reference lists numbered `1.`, equation numbers glued to the text or of an appendix, tables printed in parts, centred headings and title pages without an abstract heading are read; figure crops are tighter. Sideways pages, watermarked pages, multi-row equations and multi-panel figures are read whole; page images are trimmed to their content.

### 1.0.0 (breaking)

- **Breaking: task tools.** The 50 single-method tools are replaced by 16: `load`, `read`, `unload`; `build`, `compile` and `documents` / `presentations`; `build` and `spreadsheets`; `build`, `compile` and `diagrams` (diagrams can now be written and edited); `search` and `fetch`. There are no aliases: update prompts and allow-lists that name old tools, then run `./install.py --install` again.
- **Broken math fonts repaired**: PDFs whose `ToUnicode` map holds half surrogate pairs (seen with Aspose and Cambria Math) no longer read as U+FFFD; the map is rebuilt in memory from the embedded font.
- **Equations as text and image**: `read` returns every PDF equation as linear text with its crop, with a note when the text lacks symbols (brackets drawn as shapes) and a `warning` instead of the text when it cannot be read. The MathML, which repeated the text, is no longer sent. Only PyMuPDF is used: nothing extra to install on Linux or macOS.
- **Loop guard**: an identical reply is sent once; the second time a short notice, then an error. `again=true` sends it again, and the memory expires after 15 idle minutes.

### 0.5.0

- **`openalex_search` in `crepe-research`** (7 tools): OpenAlex works with venue, year, DOI, citation count and abstract; no key needed (the free daily budget is shared per IP address), optional `CREPE_OPENALEX_API_KEY` gives its own budget.
- **`file://` URLs in `crepe-reader`**: a `file://` URL is a valid `path`; web URLs are refused with a hint (download first, or use `fetch_webpage` for HTML).
- **Clearer routing for agents**: the skill sends local files and PDFs to `crepe-reader` first; `fetch_webpage` errors on `file://` and bare paths name `open_document`.

### 0.4.1

- **Legacy Office files checked against a real LibreOffice**: `.doc`, `.xls` and `.ppt` read through the flatpak install as well as a native one (absolute paths only); a test converts and reads real files when pandoc and LibreOffice are present. No change for users of 0.4.0.
- **`pymupdf` is capped below 2.0**: PyMuPDF 2.0 (released after 0.3.1) locates fewer tables in the PDF reader (`caption` instead of `caption+table`), which broke CI on a fresh install; the reader is tested on 1.28. Moving to 2.0 needs its own pass over the table rules.

### 0.4.0

- **Markdown slide decks in `crepe-reader`**: one frame is one page (`page_unit: slide`); TikZ blocks are kept as `diagram` items instead of vanishing; relative figure paths are resolved through the deck's folder and `defaults.yml` `resource-path` and `get_asset` attaches PDF, PNG, JPEG and SVG figures (when images are enabled); `render_page_image` shows figure files; legacy `.doc`, `.xls` and `.ppt` files are converted once by LibreOffice (`converted_from` in `open_document`) and read like their DOCX, XLSX and PPTX twins; sections keep their frame headings; slide figures without text are captioned by their frame; subtitle, author and date are reported; speaker notes with `read_pages(notes=true)`; a deck that cites nothing has no `uncited` list; raw LaTeX text (slide titles set in `center`) is kept. **`images.enabled` is now on by default** (Goose receives the images); set it to `false` in `CREPE_READER_CONFIG` for an agent that drops them.

### 0.3.1

- **`render_page_png` is now `render_page_image`** (`crepe-reader`, a rename: update any prompt or script that names the old tool). It takes `format` (`png`, the default, or `jpeg`) and renders pages of DOCX, ODT, RTF and PPTX as well as PDF; Office files are laid out by LibreOffice and the converted PDF is cached, so later pages are instant.
- **New `list_changes` tool** (`crepe-reader`, 9 tools now): tracked insertions, deletions and comments of a DOCX with author, date, the text a comment is attached to and the section.
- **Reader fixes**: a document with repeated caption numbers (a restarted appendix) no longer fails to open (the repeats become `table:1-2`, `table:1-3`); pandoc runs with `--sandbox`, so a LaTeX `\input` cannot pull in a local file or step outside `CREPE_READER_ROOTS`; `document_to_markdown` refuses to replace its source or an existing file unless `overwrite=true`; `read_section` continues long sections and oversized paragraphs with a cursor instead of cutting them silently.
- **More reader fixes**: nested list items and the code inside them are stored once (no doubled search hits); a heading followed by a long block no longer leaves an empty first page; tables keep every header row (`group / column`) and merged cells keep their columns aligned; `list_changes` anchors survive nested comments and comments that span paragraphs; the converted Office PDFs behind `render_page_image` are owner-only and expire after 7 days of disuse.
- **`install.py`**: JSON client configs (`~/.claude.json`, AGY) get a timestamped backup (the newest five are kept, so the original survives later installs) and are written atomically; an unchanged config is left alone.
- **Worker pools are safer**: a worker with unreadable output loses only its own pages (the parent computes them), and all geometry and render workers share one deadline instead of one timeout each.
- **One `.env` loader**: the second loader from the macOS merge (`crepe_mcp._env`, run at import) is removed; `crepe_mcp.config` is the only one. Semantic Scholar requests are paced and retried with backoff, and Playwright profiles are found under the system temp folder (macOS).
- **Packaging and tooling**: the sdist carries `install.py` and `skills/`; `ruff format --check` joins the pre-commit and CI gate; `crepe_mcp.__version__` now follows the package version, with a test; `dg.py --help` exits 0.

### 0.3.0 (breaking)

- **Monolith removed.** The all-in-one `crepe-mcp` server and `setup.py --legacy` are gone; use the six sub-servers (`crepe-presentations`, `crepe-documents`, `crepe-research`, `crepe-spreadsheets`, `crepe-diagrams`, `crepe-reader`). `./setup.py --install` and `--uninstall` also remove the stale `crepe` entry old installs wrote.
- **API keys live in a `.env` file**, loaded by the servers (`$CREPE_ENV_FILE`, `~/.config/crepe-mcp/.env`, `./.env`). `install.py` no longer reads `keys.md`, accepts `--tavily-key`/`--ss-key`, or writes keys into client configs. Move any key still present in an old client config into the `.env` and rotate it.
- **New `crepe-reader` sub-server** (8 tools) that reads PDF, DOCX, ODT, EPUB, HTML, LaTeX, Markdown, PPTX, XLSX and more.
- **`AGENTS.md` replaced by the `crepe` agent skill** (`skills/crepe/`, Agent Skills format), installed to `~/.agents/skills/crepe/` by `install.py`.
- Tooling: `requirements.txt` and the `dev` extra removed (`pip install . --group test`), pre-commit and CI share one gate with a coverage floor, and a hook rejects key-like literals.

---

## License

MIT © Mário Antunes
