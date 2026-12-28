"""Displayed equations: the block of lines that belongs to an equation number."""

from __future__ import annotations

import re
from dataclasses import replace
from typing import Any

from crepe_mcp.reader.boxes import Rect, centre_inside, column_range, union
from crepe_mcp.reader.document import Line, Page
from crepe_mcp.reader.heuristics import (
    INDENT,
    SAME_ROW,
    Metrics,
)
from crepe_mcp.reader.indexes import (
    CAPTION_RE,
    EQUATION_NUMBER,
    MATH_CHAR_RE,
)
from crepe_mcp.reader.regions import PROSE_WORD_RE

GLUED_NUMBER_RE = re.compile(rf"^(?P<text>.*\S)\s+(?P<label>\({EQUATION_NUMBER}\))$")

CONTINUATION = 6  # line heights within which a row opening with an operator may go on with a numbered equation

OPENING_OPERATORS = tuple("+-−±×·=<>≤≥≈")


def split_numbers(body: list[Line], page: Page, metrics: Metrics) -> list[Line]:
    """Body lines with an equation number glued to the end of its formula ('x < B (8)') cut in two. The number keeps
    the negative id of its line. A sentence that ends in '(8)' stays whole: it holds words."""
    out: list[Line] = []
    for line in body:
        match = GLUED_NUMBER_RE.match(line.text)
        at_edge = line.x1 >= column_range(page, line.column)[1] - INDENT * metrics.body_size
        if not match or not at_edge or PROSE_WORD_RE.search(match["text"]) or not MATH_CHAR_RE.search(match["text"]):
            out.append(line)
            continue
        cut = line.x1 - (line.x1 - line.x0) * len(match["label"]) / len(line.text)
        out.append(replace(line, text=match["text"], x1=cut))
        out.append(replace(line, text=match["label"], x0=cut, id=-line.id))
    return out


def drawn_glyphs(drawings: list[dict[str, Any]], block: tuple[float, float, float, float], line_height: float) -> bool:
    """True when symbols inside the block are painted as shapes (stretched brackets): small filled paths with curves.
    Fraction bars and rules are straight, so they do not count."""
    for drawing in drawings:
        rect = drawing["rect"]
        if (
            drawing.get("fill") is not None
            and any(item[0] == "c" for item in drawing["items"])
            and rect.width < rect.height <= 4 * line_height
            and centre_inside((rect.x0, rect.y0, rect.x1, rect.y1), block)
        ):
            return True
    return False


def display_block(number: Line, band: list[Line], body: list[Line], numbers: list[Line], metrics: Metrics) -> Rect:
    """The display equation around a numbered row: the row plus adjacent lines within a line height that are set
    apart from prose (indented from the column's usual left edge, or in smaller type: limits, scripts, fraction
    parts), up to the number's left edge. Growth stops at prose (three or more words), at pieces sharing a row with
    prose (inline fractions and scripts) and at other numbered rows."""
    em, line_height = metrics.body_size, metrics.line_height
    column = [line for line in body if line.column == number.column]
    lefts = [round(line.x0) for line in column] or [round(number.x0)]
    left = max(set(lefts), key=lefts.count)
    block = (float(left), number.y0, number.x0, number.y1)
    for line in band:
        block = union(block, (line.x0, line.y0, min(line.x1, number.x0), line.y1))
    own = (number.y0 + number.y1) / 2
    # numbers of the other text column stand beside this equation and own none of its rows
    rivals = [o for o in numbers if o is not number and (o.column == number.column or -1 in (o.column, number.column))]
    others = [(other.y0 + other.y1) / 2 for other in rivals]
    column_numbers = sorted((other.y0 + other.y1) / 2 for other in numbers if other.column == number.column)

    def lead(centre: float) -> str:
        row = [other for other in column if abs((other.y0 + other.y1) / 2 - centre) <= SAME_ROW * line_height]
        return min(row, key=lambda other: other.x0).text.lstrip() if row else ""

    def owner(centre: float) -> float:
        """The numbered row that a row between two numbered rows belongs to: the closer one, except that a row opening
        with an operator goes on with the equation above when the equation below opens with its own left-hand side."""
        above = max((c for c in column_numbers if c < centre), default=None)
        below = min((c for c in column_numbers if c > centre), default=None)
        if above is not None and below is not None and centre - above <= CONTINUATION * line_height:
            follows = lead(below)
            if lead(centre)[:1] in OPENING_OPERATORS and follows[:1] not in OPENING_OPERATORS and "=" in follows:
                return above
        return min([own, *others], key=lambda c: abs(c - centre))

    def in_prose_row(line: Line) -> bool:
        # the text row around the line (pieces split at inline math) starts at the column's left edge and holds prose
        centre = (line.y0 + line.y1) / 2
        row = [other for other in column if abs((other.y0 + other.y1) / 2 - centre) <= SAME_ROW * line_height]
        return (
            min(other.x0 for other in row) < left + INDENT * em
            and sum(len(PROSE_WORD_RE.findall(other.text)) for other in row) >= 3
        )

    def displayed(line: Line) -> bool:
        centre = (line.y0 + line.y1) / 2
        return (
            line is not number
            and line not in band
            and line.x1 <= number.x0 + em
            and line.x0 >= left - em
            and (line.x0 >= left + INDENT * em or metrics.smaller(line.size))
            and len(PROSE_WORD_RE.findall(line.text)) < 3
            and not CAPTION_RE.match(line.text)
            and owner(centre) == own
            and not in_prose_row(line)
        )

    grown = True
    while grown:
        grown = False
        for line in body:
            box = (line.x0, line.y0, line.x1, line.y1)
            reach = line_height * (2 if line.text.lstrip()[:1] in OPENING_OPERATORS else 1)
            near = line.y1 >= block[1] - line_height and line.y0 <= block[3] + reach
            if near and union(block, box) != block and displayed(line):
                block = union(block, box)
                grown = True
    return block
