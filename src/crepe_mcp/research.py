"""Research and web utility functions for the CREPE MCP server.

Environment variables (all prefixed CREPE_):
  CREPE_TAVILY_API_KEY           — enables web_search; warning returned if absent.
  CREPE_SEMANTIC_SCHOLAR_API_KEY — optional key for higher rate limits.
  CREPE_OPENALEX_API_KEY         — optional free key; without it the daily budget is shared per IP address.
  CREPE_HEADLESS_BROWSER_PATH    — path to a Chromium-compatible browser used by
                                   Playwright for fetch_webpage (e.g. /usr/bin/chromium).
                                   Falls back to urllib if unset or unavailable.

The `browser_lifespan` context manager is exported here for use as the FastMCP lifespan.
"""

from __future__ import annotations

import asyncio
import atexit
import glob
import html
import json
import os
import random
import re
import shutil
import signal
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from playwright.async_api import Browser  # noqa: F401

# Lazily initialized when fetch_webpage is invoked.
_playwright_instance: Any = None
_playwright_browser: Any = None
_browser_lock: asyncio.Lock | None = None
_browser_pgid: int | None = None
# Fetches currently using the browser, and the pending idle shutdown (issue #3).
_browser_users: int = 0
_idle_task: asyncio.Task | None = None
_atexit_registered = False

# Close Chromium after this many idle seconds; 0 keeps it alive until the server stops.
DEFAULT_BROWSER_IDLE_TIMEOUT = 600.0


def _browser_idle_timeout() -> float:
    """Seconds without a fetch before the browser closes (CREPE_BROWSER_IDLE_TIMEOUT)."""
    raw = os.environ.get("CREPE_BROWSER_IDLE_TIMEOUT", "").strip()
    if not raw:
        return DEFAULT_BROWSER_IDLE_TIMEOUT
    try:
        return max(float(raw), 0.0)
    except ValueError:
        return DEFAULT_BROWSER_IDLE_TIMEOUT


def _get_browser_lock() -> asyncio.Lock:
    global _browser_lock
    if _browser_lock is None:
        _browser_lock = asyncio.Lock()
    return _browser_lock


# ---------------------------------------------------------------------------
# Academic search — Semantic Scholar
# ---------------------------------------------------------------------------

# Semantic Scholar: introductory keys allow 1 request/second, the shared no-key pool often answers 429.
# Requests are paced to S2_MIN_INTERVAL per process and retried on 429/5xx/network errors with
# exponential backoff (S2_BACKOFF_BASE * 2**attempt, plus jitter), honouring Retry-After up to S2_MAX_DELAY.
S2_MIN_INTERVAL = 1.0
S2_RETRIES = 4
S2_BACKOFF_BASE = 1.0
S2_MAX_DELAY = 30.0
_s2_lock = threading.Lock()
_s2_last_request = 0.0


def _s2_pace() -> None:
    """Sleep until S2_MIN_INTERVAL has passed since the previous Semantic Scholar request."""
    global _s2_last_request
    with _s2_lock:
        wait = _s2_last_request + S2_MIN_INTERVAL - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        _s2_last_request = time.monotonic()


def _s2_delay(attempt: int, retry_after: str | None) -> float:
    """Seconds to wait before retry `attempt` (0-based): Retry-After if given, else exponential with jitter."""
    if retry_after:
        try:
            return min(max(float(retry_after), 0.0), S2_MAX_DELAY)
        except ValueError:
            pass
    return min(S2_BACKOFF_BASE * 2**attempt + random.uniform(0, S2_BACKOFF_BASE), S2_MAX_DELAY)


def _s2_get(req: urllib.request.Request) -> dict:
    """GET a Semantic Scholar URL with pacing and backoff; raises the last error when retries run out."""
    for attempt in range(S2_RETRIES + 1):
        _s2_pace()
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                return json.loads(resp.read().decode())
        except urllib.error.HTTPError as exc:
            if attempt == S2_RETRIES or not (exc.code == 429 or exc.code >= 500):
                raise
            exc.close()  # release the error response before retrying
            time.sleep(_s2_delay(attempt, exc.headers.get("Retry-After") if exc.headers else None))
        except (urllib.error.URLError, TimeoutError):
            if attempt == S2_RETRIES:
                raise
            time.sleep(_s2_delay(attempt, None))
    raise AssertionError("unreachable")


def academic_search(query: str, limit: int = 5) -> dict:
    """Search Semantic Scholar for academic papers. Reads CREPE_SEMANTIC_SCHOLAR_API_KEY if set."""
    limit = max(1, min(limit, 100))
    encoded = urllib.parse.quote(query)
    url = (
        f"https://api.semanticscholar.org/graph/v1/paper/search"
        f"?query={encoded}&limit={limit}"
        f"&fields=title,abstract,openAccessPdf,url"
    )
    headers = {"User-Agent": "Mozilla/5.0 (compatible; CREPE/1.0)"}
    api_key = os.environ.get("CREPE_SEMANTIC_SCHOLAR_API_KEY", "").strip()
    if api_key:
        headers["x-api-key"] = api_key

    req = urllib.request.Request(url, headers=headers)
    try:
        data = _s2_get(req)
    except urllib.error.HTTPError as exc:
        if exc.code == 429:
            return {
                "papers": [],
                "error": (
                    "Semantic Scholar rate limit (429). Try again shortly or configure CREPE_SEMANTIC_SCHOLAR_API_KEY."
                ),
            }

        return {"papers": [], "error": f"HTTP {exc.code}: {exc}"}
    except Exception as exc:
        return {"papers": [], "error": str(exc)}

    papers = []
    for paper in data.get("data", []):
        open_access = paper.get("openAccessPdf") or {}
        pdf_url = open_access.get("url") if isinstance(open_access, dict) else None
        link = pdf_url or paper.get("url") or "No link available"
        abstract = paper.get("abstract") or "No abstract available."
        papers.append(
            {
                "title": paper.get("title", ""),
                "link": link,
                "abstract": abstract[:400] + ("…" if len(abstract) > 400 else ""),
            }
        )
    return {"papers": papers}


OPENALEX_RETRIES = 2


def _openalex_abstract(index: object) -> str:
    """Rebuild the abstract text from OpenAlex's inverted index ({word: [positions]})."""
    if not isinstance(index, dict):
        return ""
    words: dict[int, str] = {}
    for word, positions in index.items():
        if isinstance(positions, list):
            for position in positions:
                if isinstance(position, int):
                    words[position] = word
    return " ".join(words[i] for i in sorted(words))


def openalex_search(query: str, limit: int = 5) -> dict:
    """Search OpenAlex for works (papers, books, preprints) with venue, year, DOI and citation count.

    Works without a key; CREPE_OPENALEX_API_KEY gives the free per-key daily budget instead of the one shared by
    everyone behind the same IP address.
    """
    limit = max(1, min(limit, 100))
    params = {
        "search": query,
        "per-page": str(limit),
        "select": (
            "display_name,publication_year,doi,cited_by_count,primary_location,open_access,abstract_inverted_index"
        ),
    }
    api_key = os.environ.get("CREPE_OPENALEX_API_KEY", "").strip()
    if api_key:
        params["api_key"] = api_key
    url = f"https://api.openalex.org/works?{urllib.parse.urlencode(params)}"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; CREPE/1.0)"})

    data: dict = {}
    for attempt in range(OPENALEX_RETRIES + 1):
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                data = json.loads(resp.read().decode())
            break
        except urllib.error.HTTPError as exc:
            retry_after = exc.headers.get("Retry-After") if exc.headers else None
            exc.close()
            if (exc.code == 429 or exc.code >= 500) and attempt < OPENALEX_RETRIES:
                time.sleep(_s2_delay(attempt, retry_after))
                continue
            if exc.code in (402, 403, 429):
                return {
                    "papers": [],
                    "error": (
                        f"OpenAlex daily budget or rate limit reached (HTTP {exc.code}). Try later or set "
                        "CREPE_OPENALEX_API_KEY (free key at https://openalex.org/settings/api)."
                    ),
                }
            return {"papers": [], "error": f"HTTP {exc.code}: {exc}"}
        except (urllib.error.URLError, TimeoutError) as exc:
            if attempt == OPENALEX_RETRIES:
                return {"papers": [], "error": str(exc)}
            time.sleep(_s2_delay(attempt, None))
        except Exception as exc:
            return {"papers": [], "error": str(exc)}

    papers = []
    for work in data.get("results", []):
        location = work.get("primary_location") or {}
        source = location.get("source") or {}
        open_access = work.get("open_access") or {}
        doi = work.get("doi") or ""
        link = open_access.get("oa_url") or doi or location.get("landing_page_url") or "No link available"
        abstract = _openalex_abstract(work.get("abstract_inverted_index")) or "No abstract available."
        papers.append(
            {
                "title": work.get("display_name") or "",
                "year": work.get("publication_year"),
                "venue": source.get("display_name") or "",
                "doi": doi,
                "cited_by": work.get("cited_by_count", 0),
                "link": link,
                "abstract": abstract[:400] + ("…" if len(abstract) > 400 else ""),
            }
        )
    return {"papers": papers}


def arxiv_search(query: str, limit: int = 5) -> dict:
    """Search arXiv for preprints via Atom XML API."""
    limit = max(1, min(limit, 100))
    encoded = urllib.parse.quote(query)
    url = f"https://export.arxiv.org/api/query?search_query=all:{encoded}&start=0&max_results={limit}"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; CREPE/1.0)"})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            raw_xml = resp.read().decode("utf-8")
        root = ET.fromstring(raw_xml)
    except Exception as exc:
        return {"papers": [], "error": f"arXiv query failed: {exc}"}

    ns = {"atom": "http://www.w3.org/2005/Atom"}
    papers = []
    for entry in root.findall("atom:entry", ns):
        title = (entry.findtext("atom:title", "", ns) or "").strip().replace("\n", " ")
        summary = (entry.findtext("atom:summary", "", ns) or "").strip().replace("\n", " ")
        published = entry.findtext("atom:published", "", ns) or ""
        pdf_link = ""
        for link in entry.findall("atom:link", ns):
            if link.get("title") == "pdf" or link.get("type") == "application/pdf":
                pdf_link = link.get("href", "")
                break
        if not pdf_link:
            id_text = entry.findtext("atom:id", "", ns) or ""
            if id_text:
                pdf_link = id_text.replace("/abs/", "/pdf/") + ".pdf"

        if not pdf_link:
            pdf_link = "No link available"

        papers.append(
            {
                "title": title,
                "published": published[:10],
                "link": pdf_link,
                "abstract": summary[:400] + ("…" if len(summary) > 400 else ""),
            }
        )
    return {"papers": papers}


# ---------------------------------------------------------------------------
# General web search — Tavily API (CREPE_TAVILY_API_KEY)
# ---------------------------------------------------------------------------


def web_search(query: str, max_results: int = 5) -> dict:
    """Search the web using Tavily. Returns a warning if key is absent."""
    max_results = max(1, min(max_results, 50))
    api_key = os.environ.get("CREPE_TAVILY_API_KEY", "").strip()
    if not api_key:
        return {
            "results": [],
            "warning": ("CREPE_TAVILY_API_KEY is not set. Export it in your environment to enable web search."),
        }
    payload = json.dumps(
        {
            "api_key": api_key,
            "query": query,
            "search_depth": "basic",
            "include_answer": False,
            "max_results": max_results,
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        "https://api.tavily.com/search",
        data=payload,
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        if exc.code == 401:
            return {"results": [], "error": "Invalid CREPE_TAVILY_API_KEY (401)."}
        if exc.code == 429:
            return {"results": [], "error": "Tavily rate limit hit (429)."}
        return {"results": [], "error": f"HTTP {exc.code}: {exc}"}
    except Exception as exc:
        return {"results": [], "error": str(exc)}

    results = [
        {"title": r.get("title", ""), "url": r.get("url", ""), "snippet": r.get("content", "")}
        for r in data.get("results", [])
    ]
    return {"results": results}


# ---------------------------------------------------------------------------
# Wikipedia search + read
# ---------------------------------------------------------------------------


def wikipedia_search(query: str, limit: int = 3) -> dict:
    """Search Wikipedia; return titles, URLs, and excerpts."""
    limit = max(1, min(limit, 50))
    encoded = urllib.parse.quote(query)
    url = f"https://en.wikipedia.org/w/api.php?action=query&list=search&srsearch={encoded}&format=json"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode())
    except Exception as exc:
        return {"results": [], "error": str(exc)}

    results = []
    for item in data.get("query", {}).get("search", [])[:limit]:
        title = item.get("title", "")
        snippet = html.unescape(re.sub(r"<[^>]+>", "", item.get("snippet", "")))
        page_url = f"https://en.wikipedia.org/wiki/{urllib.parse.quote(title)}"
        results.append({"title": title, "url": page_url, "excerpt": snippet})
    return {"results": results}


def wikipedia_read(title: str, max_chars: int = 15000) -> dict:
    """Fetch full plain-text of a Wikipedia article by exact title."""
    encoded = urllib.parse.quote(title)
    url = f"https://en.wikipedia.org/w/api.php?action=query&prop=extracts&explaintext=1&titles={encoded}&format=json"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode())
    except Exception as exc:
        return {"title": title, "content": "", "error": str(exc)}

    for page_id, page_info in data.get("query", {}).get("pages", {}).items():
        if page_id == "-1":
            return {"title": title, "content": "", "error": f"Article not found: {title!r}"}
        content = page_info.get("extract") or ""
        return {
            "title": page_info.get("title", title),
            "content": content[:max_chars] + ("…" if len(content) > max_chars else ""),
        }
    return {"title": title, "content": "", "error": "Unexpected empty Wikipedia response"}


# ---------------------------------------------------------------------------
# Webpage fetch — Playwright (shared browser) or urllib fallback
# ---------------------------------------------------------------------------


def _strip_html(raw: str) -> str:
    text = re.sub(
        r"<(style|script|head|meta|noscript|svg).*?>.*?</\1>",
        " ",
        raw,
        flags=re.DOTALL | re.IGNORECASE,
    )
    text = re.sub(r"<[^>]+>", " ", text)
    return html.unescape(re.sub(r"\s+", " ", text).strip())


async def fetch_webpage(url: str, max_chars: int = 15000) -> dict:
    """Extract readable plain text from a URL (http/https only).

    Uses the shared Playwright browser (launched at startup from
    CREPE_HEADLESS_BROWSER_PATH) when available, which means the browser
    is already warm and JS is fully rendered. Each call gets its own
    isolated BrowserContext that is closed after the call.

    Falls back to urllib + HTML stripping with a warning when no browser
    is configured or Playwright is unavailable.
    """
    scheme = urllib.parse.urlsplit(url).scheme.lower()
    if scheme not in ("http", "https"):
        hint = (
            "This is a local file: do not use fetch_webpage. Call the crepe-reader tool open_document with the "
            "absolute path of the file (PDF, DOCX, Markdown, ...), then read_section, search_document or read_pages."
            if scheme == "file" or not scheme
            else f"Unsupported URL scheme {scheme!r}."
        )
        return {"content": "", "error": f"{hint} fetch_webpage reads only http:// and https:// web pages."}

    browser = await _acquire_browser()
    if browser is not None:
        context = None
        try:
            # Each call gets an isolated context (cookies, cache, storage)
            # so concurrent fetches don't interfere with each other.
            context = await browser.new_context(user_agent="Mozilla/5.0 (compatible; CREPE/1.0)")
            page = await context.new_page()
            await page.goto(url, wait_until="domcontentloaded", timeout=30_000)
            # inner_text gives rendered visible text — much cleaner than
            # stripping raw HTML.
            try:
                content = await page.inner_text("body", timeout=5_000)
            except Exception:
                # Fallback: get full HTML and strip it manually.
                raw_html = await page.content()
                content = _strip_html(raw_html)
            return {"content": content[:max_chars]}
        except Exception as exc:
            return {"content": "", "error": f"Playwright fetch failed: {exc}"}
        finally:
            if context is not None:
                try:
                    await context.close()
                except Exception:
                    pass
            await _release_browser()

    # --- urllib fallback ---
    warning: str | None = (
        "CREPE_HEADLESS_BROWSER_PATH is not set or Playwright browser is not "
        "running — using urllib fallback. Output may be incomplete for "
        "JavaScript-rendered pages."
    )
    try:
        req = urllib.request.Request(
            url,
            headers={"User-Agent": "Mozilla/5.0 (compatible; CREPE/1.0)"},
        )
        with urllib.request.urlopen(req, timeout=15) as resp_obj:
            raw = resp_obj.read().decode("utf-8", errors="replace")
        content = _strip_html(raw)[:max_chars]
    except Exception as exc:
        return {"content": "", "warning": warning, "error": str(exc)}

    return {"content": content, "warning": warning}


# ---------------------------------------------------------------------------
# Browser lifespan — used by server_research.py. Pass as `lifespan=` to FastMCP.
# ---------------------------------------------------------------------------


def _kill_browser_group() -> None:
    """Kill the entire Chromium process group (idempotent).

    The PGID self-kill guard checks that the browser's process group differs
    from the Python server's own group — killing our own group would terminate
    the server process and every coroutine running inside it.
    """
    global _browser_pgid
    if _browser_pgid is not None:
        if _browser_pgid != os.getpgrp():
            try:
                os.killpg(_browser_pgid, signal.SIGKILL)
            except OSError:
                pass
        _browser_pgid = None


def _emergency_exit(_signum: int, _frame: object) -> None:
    """Module-level signal handler: immediate exit on SIGTERM/SIGINT."""
    _kill_browser_group()
    os._exit(0)


try:
    signal.signal(signal.SIGTERM, _emergency_exit)
    signal.signal(signal.SIGINT, _emergency_exit)
except (ValueError, AttributeError):
    pass


def _resolve_browser_path() -> str | None:
    browser_path = os.environ.get("CREPE_HEADLESS_BROWSER_PATH", "").strip()
    if not browser_path:
        return None
    if os.path.isfile(browser_path):
        return browser_path
    return shutil.which(browser_path)


async def _launch_browser(browser_path: str) -> tuple[Any, Any]:
    """Start Playwright and Chromium; record the browser's process group. Returns (playwright, browser)."""
    global _browser_pgid
    from playwright.async_api import async_playwright

    pw = await async_playwright().start()
    profiles_before: set[str] = set(glob.glob(os.path.join(tempfile.gettempdir(), "playwright_chromiumdev_profile-*")))
    try:
        browser = await pw.chromium.launch(
            headless=True,
            executable_path=browser_path,
            args=[
                "--no-sandbox",
                "--disable-dev-shm-usage",
                "--disable-gpu",
            ],
        )
    except BaseException:
        await pw.stop()
        raise

    profiles_after: set[str] = set(glob.glob(os.path.join(tempfile.gettempdir(), "playwright_chromiumdev_profile-*")))
    new_profiles = profiles_after - profiles_before
    if new_profiles:
        profile_dir = next(iter(new_profiles))
        try:
            result = subprocess.run(
                ["pgrep", "-f", profile_dir],
                capture_output=True,
                text=True,
                timeout=3,
            )
            pids = [int(p) for p in result.stdout.split() if p.isdigit()]
            if pids:
                _browser_pgid = os.getpgid(min(pids))
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
    return pw, browser


def _browser_alive(browser: Any) -> bool:
    try:
        return bool(browser.is_connected())
    except Exception:
        return False


async def _close_browser_locked() -> None:
    """Close Chromium and stop the Playwright driver. Caller holds the browser lock (or is shutting down)."""
    global _playwright_browser, _playwright_instance
    browser, pw = _playwright_browser, _playwright_instance
    _playwright_browser = None
    _playwright_instance = None
    if browser is not None:
        try:
            await browser.close()
        except Exception:
            pass
    _kill_browser_group()
    if pw is not None:
        try:
            await pw.stop()
        except Exception:
            pass


async def _ensure_browser_locked() -> Any:
    global _playwright_instance, _playwright_browser, _atexit_registered
    if _playwright_browser is not None:
        if _browser_alive(_playwright_browser):
            return _playwright_browser
        # Crashed or disconnected: clean up and launch a new one.
        await _close_browser_locked()

    browser_path = _resolve_browser_path()
    if browser_path is None:
        return None

    _playwright_instance, _playwright_browser = await _launch_browser(browser_path)
    if not _atexit_registered:
        atexit.register(_kill_browser_group)
        _atexit_registered = True
    return _playwright_browser


async def _ensure_browser() -> Any:
    """Lazily launch Chromium only when fetch_webpage is invoked."""
    if _playwright_browser is not None and _browser_alive(_playwright_browser):
        return _playwright_browser
    async with _get_browser_lock():
        return await _ensure_browser_locked()


def _cancel_idle_close() -> None:
    global _idle_task
    if _idle_task is not None and _idle_task is not asyncio.current_task():
        _idle_task.cancel()
    _idle_task = None


async def _idle_close(delay: float) -> None:
    global _idle_task
    await asyncio.sleep(delay)
    async with _get_browser_lock():
        if _idle_task is not asyncio.current_task():
            return  # superseded by a newer fetch
        _idle_task = None
        if _browser_users == 0:
            await _close_browser_locked()


async def _acquire_browser() -> Any:
    """Launch (or reuse) the browser for one fetch; it is never closed while in use."""
    global _browser_users
    async with _get_browser_lock():
        _cancel_idle_close()
        browser = await _ensure_browser_locked()
        if browser is not None:
            _browser_users += 1
        return browser


async def _release_browser() -> None:
    """End one fetch; the last one out schedules the idle shutdown."""
    global _browser_users, _idle_task
    async with _get_browser_lock():
        _browser_users = max(_browser_users - 1, 0)
        if _browser_users or _playwright_browser is None:
            return
        delay = _browser_idle_timeout()
        if delay > 0:
            _cancel_idle_close()
            _idle_task = asyncio.get_running_loop().create_task(_idle_close(delay))


@asynccontextmanager
async def browser_lifespan(_server: object):  # type: ignore[type-arg]
    """FastMCP lifespan context manager: manage the Playwright browser lifecycle.

    Startup is instant: Chromium is lazily launched only when fetch_webpage
    is invoked, and closed again after CREPE_BROWSER_IDLE_TIMEOUT idle seconds.
    On server shutdown, any running browser instance is stopped.
    """
    try:
        yield
    finally:
        global _browser_users
        _cancel_idle_close()
        _browser_users = 0
        await _close_browser_locked()
