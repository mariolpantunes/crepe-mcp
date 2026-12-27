"""CREPE — Research sub-server: search, fetch.

The served tools are at the end of the file. The single operations behind them are on `ops`, which is not
served.

Run as a standalone MCP server with venv/bin/crepe-research.

Environment variables (all CREPE_ prefixed):
  CREPE_TAVILY_API_KEY            — Tavily API key for the web source of search
  CREPE_SEMANTIC_SCHOLAR_API_KEY  — optional; avoids 429 rate limits
  CREPE_OPENALEX_API_KEY          — optional; own daily budget instead of the one shared per IP
  CREPE_HEADLESS_BROWSER_PATH     — Chromium path for fetch
"""

from __future__ import annotations

import re
import threading
from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from itertools import zip_longest
from typing import Annotated, Any, Literal

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from pydantic import Field

from crepe_mcp import research
from crepe_mcp.runner import run_server

RESEARCH_INSTRUCTIONS = """\
CREPE Research Engine Guidelines:
1. search(queries=[...]) asks Semantic Scholar, OpenAlex and arXiv together and merges duplicates; add
   sources 'web' (needs CREPE_TAVILY_API_KEY) or 'wikipedia' for background. Send all queries in one call.
2. fetch(targets=[...]) reads web pages (http URLs) and Wikipedia articles ('wikipedia:Title').
3. PDFs and local files are read with crepe-reader (load, then read).
"""

mcp = FastMCP("crepe-research", instructions=RESEARCH_INSTRUCTIONS, lifespan=research.browser_lifespan)
# The single operations behind the tools; not served. Tests call them directly.
ops = FastMCP("crepe-research-ops")


@ops.tool
def academic_search(query: str, limit: int = 5) -> dict:
    """Search Semantic Scholar for academic papers. No API key required.

    Returns up to `limit` results with title, link (open-access PDF preferred),
    and truncated abstract (400 chars).
    """
    return research.academic_search(query, limit=limit)


@ops.tool
def openalex_search(query: str, limit: int = 5) -> dict:
    """Search OpenAlex for scholarly works. No API key required (optional CREPE_OPENALEX_API_KEY).

    Returns title, year, venue, DOI, citation count, link (open-access URL preferred)
    and truncated abstract (400 chars). Use it for venue, citation and DOI metadata.
    """
    return research.openalex_search(query, limit=limit)


@ops.tool
def arxiv_search(query: str, limit: int = 5) -> dict:
    """Search arXiv for preprints (AI, CS, Physics, Math). No API key required.

    Returns title, publication date, PDF link, and summary.
    """
    return research.arxiv_search(query, limit=limit)


@ops.tool
def web_search(query: str, max_results: int = 5) -> dict:
    """Search the web via the Tavily API.

    Requires CREPE_TAVILY_API_KEY in the environment. Returns an empty result
    with a warning field (not an error) if the key is absent, so the agent
    can surface the message gracefully.
    """
    return research.web_search(query, max_results=max_results)


@ops.tool
def wikipedia_search(query: str, limit: int = 3) -> dict:
    """Search Wikipedia and return matching article titles, URLs, and excerpts.

    Pass the returned title to wikipedia_read to fetch the full article.
    """
    return research.wikipedia_search(query, limit=limit)


@ops.tool
def wikipedia_read(title: str, max_chars: int = 15000) -> dict:
    """Fetch the full plain-text body of a Wikipedia article.

    `title` should be the exact article title from wikipedia_search.
    Content is truncated to `max_chars` characters (default 15 000).
    """
    return research.wikipedia_read(title, max_chars=max_chars)


@ops.tool
async def fetch_webpage(url: str, max_chars: int = 15000) -> dict:
    """Extract readable plain text from an http/https HTML web page. Not for local
    files or PDFs: those go to crepe-reader open_document. Uses the
    shared Playwright browser (system Chromium at CREPE_HEADLESS_BROWSER_PATH)
    when available, so JS-rendered pages are fully loaded. Falls back to
    urllib + HTML stripping with a warning when no browser is configured."""
    return await research.fetch_webpage(url, max_chars=max_chars)


# --- the served tools ---

Source = Literal["scholar", "openalex", "arxiv", "web", "wikipedia"]
PAPER_SOURCES: tuple[Source, ...] = ("scholar", "openalex", "arxiv")
MAX_RESULTS = 30
SEARCH_SECONDS = 90.0  # clients drop a call after some minutes, and with it the answers of the sources that did reply


@dataclass
class _Answer:
    found: list[dict[str, Any]] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    done: int = 0


def _run_source(source: Source, queries: list[str], limit: int, stop: threading.Event, out: _Answer) -> None:
    """Ask one source every query. After 'stop' no new query starts; a source at its budget is not asked again."""
    ask = {
        "scholar": lambda q: academic_search(q, limit),
        "openalex": lambda q: openalex_search(q, limit),
        "arxiv": lambda q: arxiv_search(q, limit),
        "web": lambda q: web_search(q, limit),
        "wikipedia": lambda q: wikipedia_search(q, limit),
    }[source]
    for query in queries:
        if stop.is_set():
            return
        reply = ask(query)
        if problem := reply.get("error") or reply.get("warning"):
            out.problems.append(f"{source} '{query}': {problem}")
        out.found += [{**item, "source": source} for item in reply.get("papers", reply.get("results", []))]
        out.done += 1
        if "budget" in str(problem or ""):
            return


def _merge(found: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """One entry per work: the same DOI, else the same title; missing fields are filled from the other sources."""
    merged: dict[str, dict[str, Any]] = {}
    by_title: dict[str, str] = {}
    for item in found:
        title = re.sub(r"\W+", "", str(item.get("title", "")).casefold())
        doi = str(item.get("doi", "")).casefold().removeprefix("https://doi.org/")
        key = by_title.get(title) or doi or title
        if title:
            by_title[title] = key
        kept = merged.get(key)
        if kept is None:
            merged[key] = dict(item)
            continue
        for name, value in item.items():
            if value and not kept.get(name):
                kept[name] = value
        if item["source"] not in kept["source"].split("+"):
            kept["source"] += f"+{item['source']}"
    return list(merged.values())


@mcp.tool(annotations={"readOnlyHint": True})
def search(
    queries: Annotated[list[str], Field(min_length=1, max_length=5, description="One or more searches.")],
    sources: Annotated[list[Source] | None, Field(description="Default: the three paper indexes.")] = None,
    limit: Annotated[int, Field(ge=1, le=10, description="Results per query and source.")] = 5,
) -> dict[str, Any]:
    """Search papers (and, if asked, the web or Wikipedia) with several queries at once, duplicates merged."""
    chosen = list(dict.fromkeys(sources or PAPER_SOURCES))
    answers = {source: _Answer() for source in chosen}
    stop = threading.Event()
    pool = ThreadPoolExecutor(max_workers=len(chosen))
    jobs = {source: pool.submit(_run_source, source, queries, limit, stop, answers[source]) for source in chosen}
    wait(jobs.values(), timeout=SEARCH_SECONDS)
    stop.set()
    pool.shutdown(wait=False, cancel_futures=True)  # a slow source must not hold back the answers of the others
    problems: list[str] = []
    for source, job in jobs.items():
        if job.done():
            job.result()
        else:
            problems.append(
                f"{source}: no answer in {SEARCH_SECONDS:.0f} s, {answers[source].done} of {len(queries)} queries done"
            )
        problems += answers[source].problems
    # one result of each source in turn, so that the cut does not drop a whole source
    mixed = [item for row in zip_longest(*(list(a.found) for a in answers.values())) for item in row if item]
    results = _merge(mixed)
    if not results and problems:
        raise ToolError(" | ".join(problems))
    reply: dict[str, Any] = {"results": results[:MAX_RESULTS], "found": len(results)}
    if problems:
        reply["problems"] = problems
    return reply


@mcp.tool(annotations={"readOnlyHint": True})
async def fetch(
    targets: Annotated[
        list[str], Field(min_length=1, max_length=5, description="http(s) URLs or 'wikipedia:<title>'.")
    ],
    max_chars: Annotated[int, Field(ge=500, le=30000, description="Most characters per target.")] = 10000,
) -> dict[str, Any]:
    """Read the text of web pages and Wikipedia articles."""
    pages: list[dict[str, Any]] = []
    for target in targets:
        if target.startswith("wikipedia:"):
            reply = wikipedia_read(target.removeprefix("wikipedia:").strip(), max_chars)
        else:
            reply = await fetch_webpage(target, max_chars)
        pages.append({"target": target, **reply})
    if all(p.get("error") for p in pages):
        raise ToolError(" | ".join(f"{p['target']}: {p['error']}" for p in pages))
    return {"pages": pages}


def main() -> None:
    """Console-script entrypoint for the standalone crepe-research server."""
    run_server(mcp)


if __name__ == "__main__":
    main()
