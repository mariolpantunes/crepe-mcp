Read when: the user gives you an existing file to read, summarise, review, cite from or reuse (server `crepe-reader`, 3 tools).

# Reader

Reads PDF, DOCX, ODT, RTF, EPUB, HTML, LaTeX, reStructuredText, Markdown, Org, Jupyter, PPTX, XLSX and CSV without any model: the file is read once into pages, sections, paragraphs and numbered items, and each call returns only what you ask for. Every tool takes `path`, the **absolute** path of the file (a `file://` URL is accepted too). This is the tool for every local PDF, never `pdftotext` or web fetching. Web URLs are not read: for a PDF at a URL, `curl -L -o /tmp/doc.pdf URL` and pass that path; for an HTML page use `fetch` of `crepe-research`.

```
load(path)    -> title, format, pages, parts, outline, item ids by kind, tracked-change counts, warnings
read(path, pages?, sections?, items?, queries?, images?, changes?, part?, cursor?, references?, notes?, save_to?)
unload(path)  -> deletes the extracted text; do it when done with a confidential file
```

## How to read

1. `load` first. The outline tells you which sections exist; `items` lists the figure, table and equation ids.
2. Then ask for everything you need in **one** `read`, for example `read(path, sections=["Method"], items=["equation:3","table:II"], queries=["dataset","baseline"])`. Each target has its own status, so one wrong id does not lose the rest.
3. `pages` takes `"3"`, `"4-8"`, `"9-"` or `"2,5-7"`. With no target, `read` returns the text from page 1. A reply holds about 12,000 characters per text target: continue with the `next` cursor in `cursor`, for the same single section or page range.
4. Reference list entries are left out of page text unless `references=true`; `items=["reference"]` lists them. A kind name (`figure`, `table`, `equation`, ...) lists that kind.
5. Quote numbers from the item (tables arrive as Markdown, equations as text and image), not from the caption alone.
6. `images=["page:5"]` or an item id shows what text cannot (a scanned page, a layout, a chart). With `save_to="/abs/page.png"` (one page) it saves the image so a deck can embed it. `save_to="/abs/copy.md"` writes the whole document as Markdown to reuse in `build`; an existing file is refused. The other targets of the call are answered as well.
7. A DOCX is read in its accepted view. Use `changes=true` when the user asks what reviewers changed or commented.

## Pages

- PDF: the real page numbers. A bundle (cover sheet, manuscript, response letter) shows its `parts`; use `part="manuscript"` to stay inside the main copy.
- Other formats have no pages: a "page" is a reading chunk of about 3,500 characters cut between blocks. Page numbers are stable for a given file but are not printed pages.
- A reply already given is not sent again: a repeated request answers "Same result", then fails. Do something else; pass `again=true` only if the earlier reply left your context.
- A PDF equation comes as text and image: trust the image where they differ (its `note` says what the text lacks).
- `load` warns about PDF pages without a text layer (scans). They cannot be read as text: use `read(images=["page:<n>"])`.

## Limits

- Tables, equations and figures are located by rules, not by a model; the reply flags items it could not locate. Check important numbers against the page image.
- Images of items are attached only if the server enables them (`images.enabled`). PDF items are cropped; figures of a Markdown deck are found through the deck's folder and the `resource-path` of the `defaults.yml` next to it (relative PDF, PNG, JPEG, SVG paths only) and the reply gives `resolved_path` or why the file is missing. `read(images=["page:1"])` also shows a PNG, JPEG or SVG figure file.
- Legacy `.doc`, `.xls` and `.ppt` files are converted once by LibreOffice (which must be installed) and then read like DOCX, XLSX and PPTX; `load` shows `converted_from`.
- A Markdown slide deck (short frames with figures, notes, columns or raw LaTeX, or `slide-level` set) is read with `page_unit: slide`: one frame is one page, a section read keeps the frame headings as `## Title`, TikZ blocks are `diagram` items (node labels and source, marker `[diagram N]`), assets carry their `frame`, `load` gives subtitle, author and date, and `read(notes=true)` adds the speaker notes.
- `CREPE_READER_ROOTS` (folders separated like PATH) can restrict the readable folders; a path outside them is refused.
- Extraction is cached under the system temp folder (`CREPE_SCRATCH_BASE`); a changed file is read again.
