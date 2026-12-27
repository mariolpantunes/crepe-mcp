Read when: finding papers, web pages or background knowledge (server `crepe-research`, 2 tools).

# Research

```
search(queries, sources?, limit=5)   -> merged results, `found`, `problems`
fetch(targets, max_chars=10000)      -> text of each page
```

- `queries`: up to 5 searches in one call. Ask all of them at once.
- `sources`: default `scholar` (Semantic Scholar), `openalex` (venue, year, DOI, citations) and `arxiv`. Add `web` (Tavily, needs `CREPE_TAVILY_API_KEY`) or `wikipedia` for news and background.
- The same work from several sources is one result (same DOI, else same title); `source` says who found it.
- `targets`: up to 5 http(s) URLs or `wikipedia:<exact title>`. HTML pages only, not local files, `file://` or PDFs: use `crepe-reader` `load` (see `references/reader.md`). Chromium renders JavaScript pages; without a browser it falls back to plain HTML stripping and says so in a warning.
- Keys are optional except for `web`; `CREPE_SEMANTIC_SCHOLAR_API_KEY` and `CREPE_OPENALEX_API_KEY` only raise the limits.

## Rules

- Cite what you found: title, authors, year and URL from the result, never from memory.
- A source that fails, or gives no answer in 90 seconds, is listed in `problems` and the others still answer: report it. Do not repeat the search for a source at its budget. Never ask for a key in the chat.
- Raise `limit` or rephrase before concluding that nothing exists. Results are summaries: `fetch` the text you quote.
