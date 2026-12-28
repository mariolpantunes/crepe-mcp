"""Numbered assets and their mentions, built after paragraphs and sections (deterministic, no LLM).

Kinds covered: figure, table, equation, algorithm, listing and reference. Tolerances are relative to the
document's body size and line height (see ``heuristics``):
- figure/table captions are caption paragraphs starting with a label (``FIGURE 3.``, ``Fig. 1.``,
  ``TABLE I``, ``Table 1:``, ``Fig. 5(a).``); the region is the nearest raster image, vector-drawing cluster or table
  found by PyMuPDF ``find_tables`` above or below the caption whose centre lies in the caption's column. A table
  is limited by its rules, not by the page: it ends at its last rule, so when no further rule of its own follows
  and the next page opens with rules with the same ends, it carries on there (``last_page``);
- equations are lines holding only ``(n)`` that are the rightmost item of their row, in the right half
  of the column; the equation text is the rest of that row;
- algorithms/listings start at a label line with a column-wide rule at its top and end at the next
  column-wide rule below it;
- references are the numbered ``[k]`` entries of the References section;
- mentions are label citations in text and captions (``Fig. 3``, ``Table II``, ``Eq. (5)``,
  ``Algorithm 1``, ``[12]``, ``[3]–[5]``), resolved within the same submission part; where only the parts of
  an item are numbered, a citation of the whole (``Fig. 5``) names every part of it (``5a``, ``5b``); a citation range
  never extends past the part's highest reference number; a bare ``(n)`` matching an equation number is a
  weak mention.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from crepe_mcp.reader.boxes import Rect, centre_inside, column_range, line_box, text_rows, union
from crepe_mcp.reader.displays import display_block, drawn_glyphs, split_numbers
from crepe_mcp.reader.document import Line, Page
from crepe_mcp.reader.equations import equation_text
from crepe_mcp.reader.heuristics import (
    RULE_ALIGNMENT,
    SAME_ROW,
    Metrics,
)
from crepe_mcp.reader.indexes import (
    CAPTION_RE,
    EQUATION_NUMBER,
    LABEL_END,
    LABEL_NUMBER,
    LABEL_ONLY_RE,
    PROOF_RE,
    REFERENCES_RE,
    SENTENCE_END_RE,
    STATEMENT_RE,
    Paragraph,
    Section,
)
from crepe_mcp.reader.mentions import Mention, find_mentions, item_number
from crepe_mcp.reader.regions import (
    Geometry,
    image_before,
    nearest_region,
    on_background,
    owns_region,
    page_geometry,
    under_panels,
    usual_text_blocks,
    whole_figure,
)
from crepe_mcp.reader.tables import merge_tables, table_run, table_text
from crepe_mcp.reader.unicode_repair import open_pdf

FIGURE_TABLE_RE = re.compile(
    rf"^(?P<kind>figure|fig|table|tab)\.?\s*(?P<number>{LABEL_NUMBER}){LABEL_END}", re.IGNORECASE
)
BLOCK_RE = re.compile(r"^(?P<kind>algorithm|listing)\s+(?P<number>\d+)\b", re.IGNORECASE)
UNREADABLE = "unreadable"  # content format of an equation whose text holds unreadable characters
PARTIAL = "partial"  # readable text without the symbols painted as shapes (stretched brackets)
EQUATION_NUMBER_RE = re.compile(rf"^\((?P<number>{EQUATION_NUMBER})\)$")
REFERENCE_RE = re.compile(r"^(?:\[(?P<number>\d{1,4})\]|(?P<dotted>\d{1,4})\.(?=\s|$))")
STATEMENT_BUDGET = 3000  # characters of a statement and its proof (reply budget)


@dataclass
class Asset:
    id: str
    kind: str
    number: str
    label: str
    page: int
    bbox: Rect | None
    caption: str
    content: str
    content_format: str
    method: str
    confidence: str
    paragraph: int
    column: int = 0
    y: float = 0.0
    seq: int = 0
    segment: int = 0
    last_page: int = 0  # a table ends at its last rule, which may be on a later page


TITLED_RE = re.compile(r"\s*(?:fig(?:ure)?|table)\b\.?\s*[\w.]*\w\s*[.:|–—-]\s*[^\W\d_]", re.IGNORECASE)
CONTINUED_RE = re.compile(r"\bcont(?:inued|inuation|\.|')", re.IGNORECASE)


@dataclass
class _Found:
    """Where the drawing or table of a caption is, and how it was found."""

    method: str = "caption"
    confidence: str = "low"
    bbox: Rect | None = None


class _AssetBuilder:
    """Finds the numbered items of a PDF, one method per kind; `assets` holds them by submission part and id."""

    def __init__(
        self,
        doc: Any,
        pages: list[Page],
        paragraphs: list[Paragraph],
        sections: list[Section],
        segment_of_page: dict[int, int],
        metrics: Metrics,
    ) -> None:
        self.doc = doc
        self.pages = pages
        self.paragraphs = paragraphs
        self.sections = sections
        self.segment_of_page = segment_of_page
        self.metrics = metrics
        self.tolerance = SAME_ROW * metrics.line_height
        self.assets: dict[tuple[int, str], Asset] = {}
        self.page_by_number = {page.number: page for page in pages}
        self.lines_by_id = {line.id: line for page in pages for line in page.lines}
        self.paragraph_of_line = {
            line_id: paragraph.id
            for paragraph in paragraphs
            for line_id in range(paragraph.first_line, paragraph.last_line + 1)
        }
        self.captions: list[tuple[Paragraph, str, re.Match[str]]] = []
        for paragraph in paragraphs:
            match = FIGURE_TABLE_RE.match(paragraph.text) if paragraph.kind == "caption" else None
            if match:
                kind = "figure" if match["kind"].lower().startswith("fig") else "table"
                self.captions.append((paragraph, kind, match))
        self.table_pages = {self._first_line(p).page for p, kind, _ in self.captions if kind == "table"}
        self.text_blocks = usual_text_blocks(pages)
        self._drawings: dict[int, list[dict[str, Any]]] = {}
        self._geometries: dict[int, Geometry] = {}

    # What the methods share

    def _first_line(self, paragraph: Paragraph) -> Line:
        return self.lines_by_id[paragraph.first_line]

    def _drawings_of(self, number: int) -> list[dict[str, Any]]:
        """The vector graphics of a page, read once and shared by the geometry, the tables and the equations."""
        if number not in self._drawings:
            self._drawings[number] = self.doc[number - 1].get_drawings()
        return self._drawings[number]

    def _geometry_of(self, number: int) -> Geometry:
        """Images, drawings and rules of a page; its tables only when a table caption stands there (they cost most)."""
        if number not in self._geometries:
            self._geometries[number] = page_geometry(
                self.doc[number - 1],
                self.page_by_number[number],
                number in self.table_pages,
                self.metrics,
                self._text_block(number),
                self._drawings_of(number),
            )
        return self._geometries[number]

    def _text_block(self, number: int) -> tuple[float, float]:
        page = self.page_by_number[number]
        return self.text_blocks.get((page.width, page.height), (0.0, page.height))

    def _caption_lines(self, number: int) -> list[Line]:
        return [line for line in self.page_by_number[number].body_lines() if CAPTION_RE.match(line.text)]

    def _add(self, asset: Asset) -> None:
        asset.segment = self.segment_of_page.get(asset.page, 0)
        key = (asset.segment, asset.id)
        kept = self.assets.get(key)
        # a label printed without its text (a stray 'Fig. 1.' above the figure) loses to the caption carrying it, and
        # so does a line of prose opening with the label ('Figure 3).')
        if (
            kept is None
            or (LABEL_ONLY_RE.match(kept.caption.strip()) and not LABEL_ONLY_RE.match(asset.caption.strip()))
            or (kept.bbox is None and TITLED_RE.match(asset.caption) and not TITLED_RE.match(kept.caption))
        ):
            self.assets[key] = asset
        elif (
            asset.kind in ("figure", "table")
            and TITLED_RE.match(asset.caption)
            and asset.caption.strip().lower() != kept.caption.strip().lower()
            and not CONTINUED_RE.search(asset.caption)
        ):
            # the authors gave two items the same number: the second one stays readable under its own id
            asset.id = f"{asset.id}b"
            self.assets.setdefault((asset.segment, asset.id), asset)

    # Figures and tables

    def add_captioned(self) -> None:
        """The figure or table of every caption: the region found next to it and the text inside."""
        for paragraph, kind, match in self.captions:
            first = self._first_line(paragraph)
            page = self.page_by_number[first.page]
            lines = [
                line
                for number in range(paragraph.first_line, paragraph.last_line + 1)
                if (line := self.lines_by_id.get(number)) and line.page == first.page
            ]
            caption = (
                min(line.x0 for line in lines),
                first.y0,
                max(line.x1 for line in lines),
                max(line.y1 for line in lines),
            )
            others = [line for line in page.body_lines() if line not in lines]
            content, content_format, last_page = "", "text", first.page
            if kind == "figure":
                found = self._find_figure(caption, first, page)
                if (region := found.bbox) is not None:
                    content = "\n".join(line.text for line in others if centre_inside(line_box(line), region))
            else:
                found = self._find_table(caption, first, page)
                if found.bbox is not None:
                    content, content_format, last_page = self._read_table(found, first.page)
                elif page.sideways:  # the rules run the other way and no grid is read: the item is the whole page
                    turned = page.body_lines()
                    found = _Found(
                        "sideways page",
                        "medium",
                        (
                            min(line.x0 for line in turned),
                            min(line.y0 for line in turned),
                            max(line.x1 for line in turned),
                            max(line.y1 for line in turned),
                        ),
                    )
                    content = "\n".join(line.text for line in others)
            number = item_number(match["number"])
            self._add(
                Asset(
                    id=f"{kind}:{number}",
                    kind=kind,
                    number=number,
                    label=match[0],
                    page=first.page,
                    bbox=found.bbox,
                    caption=paragraph.text,
                    content=content,
                    content_format=content_format,
                    method=found.method,
                    confidence=found.confidence,
                    paragraph=paragraph.id,
                    column=first.column,
                    y=first.y0,
                    last_page=last_page,
                )
            )

    def _find_figure(self, caption: Rect, first: Line, page: Page) -> _Found:
        geometry = self._geometry_of(page.number)
        options = [("caption+image", "high", rect) for rect in geometry.images]
        options += [("caption+drawing", "medium", rect) for rect in geometry.shapes]
        choice = nearest_region(caption, options, column_range(page, first.column), self.metrics)
        found = _Found(*choice) if choice else _Found()
        background = on_background(caption, geometry.backgrounds, self.metrics)
        if found.bbox is not None and found.bbox[1] >= caption[3] - self.tolerance:
            region = found.bbox
            later = [line for line in self._caption_lines(page.number) if line.y0 > caption[3]]
            if any(owns_region(line, region, page, self.metrics) for line in later):
                # the drawing below stands right above the next caption: look above this one first
                above = whole_figure(caption, None, geometry, page, self.metrics) or background
                if above is not None:
                    found = _Found("caption+drawing", "medium", above)
        whole = whole_figure(caption, found.bbox, geometry, page, self.metrics)
        if whole is not None:
            found = _Found("caption+drawing", "medium", whole) if found.bbox is None else replace(found, bbox=whole)
        if found.bbox is None and background is not None:
            found = _Found("caption+drawing", "medium", background)
        if found.bbox is None and (before := image_before(first, geometry.images, page, self.metrics)) is not None:
            found = _Found("caption+image", "medium", before)
        return found

    def _find_table(self, caption: Rect, first: Line, page: Page) -> _Found:
        geometry = self._geometry_of(page.number)
        panels = under_panels(caption, geometry.ruled, page, self.metrics)
        if panels is not None:
            return _Found("caption+panels", "medium", panels)
        options = [("caption+table", "high", rect) for rect in geometry.tables]
        options += [("caption+rules", "medium", rect) for rect in geometry.ruled]
        choice = nearest_region(caption, options, column_range(page, first.column), self.metrics)
        return _Found(*choice) if choice else _Found()

    def _read_table(self, found: _Found, page_number: int) -> tuple[str, str, int]:
        """Content, content format and last page of a table; sets how far its text can be trusted."""
        assert found.bbox is not None
        run = [(page_number, found.bbox)]
        if found.method == "caption+rules":
            run = table_run(
                page_number,
                found.bbox,
                lambda number: self._geometry_of(number).joined,
                self._caption_lines,
                self._text_block,
                max(self.page_by_number),
                RULE_ALIGNMENT * self.metrics.body_size,
            )
        texts = [
            table_text(self.doc[number - 1], part, self.page_by_number[number], self.metrics, self._drawings_of(number))
            for number, part in run
        ]
        content, content_format = merge_tables([(text, text_format) for text, text_format, _ in texts])
        found.confidence = "high" if texts[0][2] == "lines" and found.method == "caption+table" else "medium"
        return content, content_format, run[-1][0]

    # Algorithms and listings

    def add_blocks(self) -> None:
        """Algorithms and listings: a label under a column-wide rule, up to the next such rule."""
        em, tolerance = self.metrics.body_size, self.tolerance
        for page in self.pages:
            body = page.body_lines()
            for line in body:
                match = BLOCK_RE.match(line.text)
                if not match:
                    continue
                left, right = column_range(page, line.column)
                rules = [
                    rule
                    for rule in self._geometry_of(page.number).rules
                    if rule[0] <= left + em and rule[2] >= right - em
                ]
                top = next((rule[1] for rule in rules if abs(rule[1] - line.y0) <= tolerance), None)
                if top is None:
                    continue  # a sentence such as "Algorithm 1 details ..." rather than an algorithm block
                closing = [rule[1] for rule in rules if rule[1] > line.y1 + tolerance]
                end = min(closing) if closing else max(other.y1 for other in body)
                inside = [
                    other
                    for other in body
                    if other.id != line.id
                    and other.y0 >= line.y1 - tolerance
                    and other.y1 <= end + tolerance
                    and other.x0 >= left - em
                    and other.x1 <= right + em
                ]
                kind, number = match["kind"].lower(), item_number(match["number"])
                self._add(
                    Asset(
                        id=f"{kind}:{number}",
                        kind=kind,
                        number=number,
                        label=match[0],
                        page=page.number,
                        bbox=(left, top, right, end),
                        caption=line.text,
                        content="\n".join(text_rows(inside, tolerance)),
                        content_format="text",
                        method="caption+rules",
                        confidence="high",
                        paragraph=self.paragraph_of_line.get(line.id, 0),
                        column=line.column,
                        y=line.y0,
                    )
                )

    # Equations

    def add_equations(self) -> None:
        """Displayed equations, found by their number: the rightmost item of its row, in the right column half."""
        for page in self.pages:
            body = split_numbers(page.body_lines(), page, self.metrics)
            numbered = [(line, match) for line in body if (match := EQUATION_NUMBER_RE.match(line.text))]
            number_lines = [line for line, _ in numbered]
            for line, match in numbered:
                left, right = column_range(page, line.column)
                centre = (line.y0 + line.y1) / 2
                row = [
                    other
                    for other in body
                    if other.id != line.id
                    and (other.column == line.column or -1 in (other.column, line.column))
                    and abs((other.y0 + other.y1) / 2 - centre) <= self.tolerance
                ]
                if line.x0 < (left + right) / 2 or any(other.x0 >= line.x1 for other in row):
                    continue
                band = [other for other in row if not EQUATION_NUMBER_RE.match(other.text)]
                block = display_block(line, band, body, number_lines, self.metrics)
                content, content_format, confidence = self._read_equation(page, line, block, body)
                number = item_number(match["number"])
                self._add(
                    Asset(
                        id=f"equation:{number}",
                        kind="equation",
                        number=number,
                        label=line.text,
                        page=page.number,
                        bbox=union(block, line_box(line)),
                        caption="",
                        content=content,
                        content_format=content_format,
                        method="number-line",
                        confidence=confidence,
                        paragraph=self.paragraph_of_line.get(abs(line.id), 0),
                        column=line.column,
                        y=line.y0,
                    )
                )

    def _read_equation(self, page: Page, number_line: Line, block: Rect, body: list[Line]) -> tuple[str, str, str]:
        """Content, content format and confidence of a displayed equation."""
        drawings = self._drawings_of(page.number)
        content, confidence = equation_text(self.doc[page.number - 1], block, line_box(number_line), drawings)
        content_format = "text+mathml"
        if not content:
            inside = [line for line in body if line is not number_line and centre_inside(line_box(line), block)]
            content, content_format, confidence = "\n".join(text_rows(inside, self.tolerance)), "text", "low"
        if "\ufffd" in content:
            content_format = UNREADABLE
        elif content and drawn_glyphs(drawings, block, self.metrics.line_height):
            content_format = PARTIAL
        return content, content_format, confidence

    # Theorems, definitions and their proofs

    def add_statements(self) -> None:
        """Theorems, lemmas, definitions, ... with their proof; run after add_equations, whose text they show."""
        displays: dict[int, list[Asset]] = {}
        for asset in self.assets.values():
            if asset.kind == "equation" and asset.bbox is not None:
                displays.setdefault(asset.page, []).append(asset)
        for index, paragraph in enumerate(self.paragraphs):
            match = STATEMENT_RE.match(paragraph.text) if paragraph.kind == "text" else None
            if not match:
                continue
            kind, number = match["kind"].lower(), item_number(match["number"])
            first = self._first_line(paragraph)
            self._add(
                Asset(
                    id=f"{kind}:{number}",
                    kind="statement",
                    number=number,
                    label=match[0].rstrip(".: "),
                    page=paragraph.page,
                    bbox=None,
                    caption="",
                    content=self._statement_text(index, displays),
                    content_format="text",
                    method="label-paragraph",
                    confidence="medium",
                    paragraph=paragraph.id,
                    column=first.column,
                    y=first.y0,
                )
            )

    def _statement_text(self, index: int, displays: dict[int, list[Asset]]) -> str:
        """A statement runs until a paragraph ends a sentence (displays may interrupt it), then comes its proof."""
        opening = self.paragraphs[index]
        parts = [opening.text]
        shown: set[str] = set()
        in_proof = False
        for paragraph in self.paragraphs[index + 1 :]:
            stop = paragraph.kind == "heading" or paragraph.section != opening.section
            if stop or STATEMENT_RE.match(paragraph.text):
                break
            if PROOF_RE.match(paragraph.text):
                in_proof = True
            elif not in_proof and SENTENCE_END_RE.search(parts[-1]):
                break
            first = self._first_line(paragraph)
            box, on_page = line_box(first), displays.get(first.page, [])
            display = next((shot for shot in on_page if shot.bbox and centre_inside(box, shot.bbox)), None)
            if display is None:
                if paragraph.text:
                    parts.append(paragraph.text)
            elif display.id not in shown:  # the rebuilt equation, once, in place of its loose pieces
                shown.add(display.id)
                parts.append(f"{display.content.split(chr(10))[0]}   ({display.number})")
            if sum(map(len, parts)) > STATEMENT_BUDGET or paragraph.text.rstrip().endswith(("∎", "□")):
                break
        return "\n\n".join(parts)[:STATEMENT_BUDGET]

    # References

    def add_references(self) -> None:
        """The numbered entries of the References sections."""
        for section in self.sections:
            if not REFERENCES_RE.match(section.title):
                continue
            later = [s.paragraph for s in self.sections if s.id > section.id and s.level <= section.level]
            end = min(later, default=len(self.paragraphs) + 1)
            for paragraph in self.paragraphs:
                match = REFERENCE_RE.match(paragraph.text) if paragraph.kind == "reference" else None
                if not match or not section.paragraph < paragraph.id < end:
                    continue
                number = item_number(match["number"] or match["dotted"])
                first = self._first_line(paragraph)
                self._add(
                    Asset(
                        id=f"reference:{number}",
                        kind="reference",
                        number=number,
                        label=match[0],
                        page=paragraph.page,
                        bbox=None,
                        caption="",
                        content=paragraph.text,
                        content_format="text",
                        method="numbered-entry",
                        confidence="high",
                        paragraph=paragraph.id,
                        column=first.column,
                        y=first.y0,
                    )
                )


def build_assets(
    pdf_path: Path,
    pages: list[Page],
    paragraphs: list[Paragraph],
    sections: list[Section],
    segment_of_page: dict[int, int],
    metrics: Metrics,
) -> tuple[list[Asset], list[Mention]]:
    """Detect numbered assets and the paragraphs citing them, per submission part (e.g. manuscript copy)."""
    with open_pdf(pdf_path) as doc:
        builder = _AssetBuilder(doc, pages, paragraphs, sections, segment_of_page, metrics)
        builder.add_captioned()
        builder.add_blocks()
        builder.add_equations()
        builder.add_statements()
        builder.add_references()
    ordered = sorted(builder.assets.values(), key=lambda a: (a.page, a.column, a.y, a.kind, a.id))
    for seq, asset in enumerate(ordered):
        asset.seq = seq
    return ordered, find_mentions(paragraphs, builder.assets, segment_of_page)
