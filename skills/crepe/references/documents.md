Read when: writing or compiling an A4 report, article or paper (server `crepe-documents`, 3 tools).

# A4 documents

## Workflow

```
build(meta?, edits=[{chapter, section?, title, content, level?}, ...])  -> document_id and the chapters
compile(document_id, output_path, format, previews?)                    -> checks, then writes 'pdf' or 'docx'
documents(document_id?, action?)                                        -> list, show, export, delete
```

To change a chapter or section that exists, send only what changes: an omitted `title`, `content` or `level` stays as it is.

`meta` holds title, subtitle, author, institute, date, abstract, paper_size, margin, font_size, toc, number_sections (defaults `a4paper`, `2.5cm`, `11pt`, contents and numbering on; author and institute default to the user's own values).
An edit without `section` writes the chapter (`content` is its introduction); with `section` it writes that section; `delete=true` removes the chapter. Edits apply in order, so a chapter comes before its sections.
`action="export"` with `output_path` writes the Markdown source; `action="delete"` needs `confirm=true`.

## Structure

Chapters are `#`, sections `##`, subsections `###` (`level` 2 or 3). `content` is Pandoc Markdown. Indexes are zero-based; an index past the end appends.

## Content

````markdown
Paragraphs, lists, **bold**, *italic*, `code`.

| Col A | Col B |
|-------|-------|
| 1     | 2     |

![Caption text](/absolute/path/figure.png){width=80%}

$$ \int_0^\infty e^{-x^2} dx = \frac{\sqrt{\pi}}{2} $$
````

Citations (`[@key]`) need pandoc-citeproc and are not enabled by default.

Forbidden, as for slides: `\includegraphics`, `\begin{center}` and any raw LaTeX environment. They break DOCX and sometimes lualatex. Use Markdown figures and tables.

## Compile

| `format` | Engine | Notes |
|----------|--------|-------|
| `pdf` | pandoc + lualatex | Full LaTeX available, but keep to Markdown. Takes several seconds. |
| `docx` | pandoc DOCX writer | No raw LaTeX. `reference_doc` is an optional `.docx` template for styling. |

`output_path` must be absolute; images must exist on disk at that moment. Without `output_path`, `compile` only checks. Issues carry `chapter_index` and `section_index`: fix with `build`, compile again.
