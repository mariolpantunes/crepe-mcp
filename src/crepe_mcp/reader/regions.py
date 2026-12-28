"""What is drawn on a page, and which part of it belongs to a caption (figures and table rules)."""

from __future__ import annotations

import re
import statistics
from dataclasses import dataclass, field
from typing import Any

import pymupdf as fitz

from crepe_mcp.reader.boxes import (
    Rect,
    as_rect,
    centre_inside,
    cluster_rects,
    column_range,
    is_near,
    join_rules,
    line_box,
    union,
)
from crepe_mcp.reader.document import Line, Page
from crepe_mcp.reader.heuristics import (
    CAPTION_REGION,
    FIGURE_MIN_HEIGHT,
    FIGURE_MIN_WIDTH,
    RULE_ALIGNMENT,
    RULE_MAX_THICKNESS,
    RULE_MIN_LENGTH,
    SAME_ROW,
    Metrics,
)
from crepe_mcp.reader.indexes import (
    CAPTION_RE,
)

PANEL_RE = re.compile(r"^\([a-z]\)\s")  # '(a) Inclusion criteria', the title of a part of a table

PROSE_WORD_RE = re.compile(r"\b(?!(?:max|min|sup|inf|lim|log|exp|argmax|argmin|if|otherwise)\b)[A-Za-z]{3,}\b")

WHITE = 0.99  # every colour component at least this: white

CLOSING_RULE_REACH = 2  # line heights below the text block within which a rule still closes a table

FIGURE_PROSE_WORDS = 4  # words that make a line of body type above a figure running text rather than a label

FIGURE_CAPTION_REACH = 8  # line heights between the drawings and the caption (axis titles, panel captions)


@dataclass
class Geometry:
    images: list[Rect] = field(default_factory=list)
    shapes: list[Rect] = field(default_factory=list)
    pieces: list[Rect] = field(default_factory=list)  # every drawn part, also those too small to be a figure alone
    backgrounds: list[Rect] = field(default_factory=list)  # white areas: they show where a plot lies, not its edge
    rules: list[Rect] = field(default_factory=list)
    tables: list[Rect] = field(default_factory=list)
    joined: list[Rect] = field(default_factory=list)  # rule pieces of one row joined, top to bottom
    ruled: list[Rect] = field(default_factory=list)  # table regions bounded by aligned horizontal rules


def usual_text_blocks(pages: list[Page]) -> dict[tuple[float, float], tuple[float, float]]:
    """Usual top and bottom of body text for each page size (median over the pages of that size)."""
    extents: dict[tuple[float, float], list[tuple[float, float]]] = {}
    for page in pages:
        body = page.body_lines()
        if body:
            extents.setdefault((page.width, page.height), []).append(
                (min(line.y0 for line in body), max(line.y1 for line in body))
            )
    return {
        size: (statistics.median(top for top, _ in values), statistics.median(bottom for _, bottom in values))
        for size, values in extents.items()
    }


def page_geometry(
    pdf_page: Any,
    page: Page,
    with_tables: bool,
    metrics: Metrics,
    text_block: tuple[float, float],
    drawings: list[dict[str, Any]] | None = None,
) -> Geometry:
    em, line_height = metrics.body_size, metrics.line_height
    top, bottom = text_block[0] - SAME_ROW * line_height, text_block[1] + SAME_ROW * line_height

    def beyond_text(rect: Rect) -> bool:
        # outside the page size's usual text block, e.g. a journal logo in the top margin; floats at the top
        # of a page lie inside it even when no text line precedes them on that page
        return rect[3] <= top or rect[1] >= bottom

    geometry = Geometry()
    # image blocks are all that is needed here: the "blocks" form lists them with their boxes and, unlike "dict",
    # does not copy the image data (same boxes, several times faster)
    for block in pdf_page.get_text("blocks", flags=fitz.TEXTFLAGS_DICT):
        if block[6] == 1:
            rect = as_rect(block[:4])
            if not beyond_text(rect):
                geometry.images.append(rect)
    pieces: list[Rect] = []
    paths: list[dict[str, Any]] = pdf_page.get_drawings() if drawings is None else drawings
    for drawing in paths:
        rect = as_rect(drawing["rect"])
        width, height = rect[2] - rect[0], rect[3] - rect[1]
        rule = height <= RULE_MAX_THICKNESS * em and width >= RULE_MIN_LENGTH * em
        # the rule that closes a table filling the page stands just below the last line of text
        if beyond_text(rect) and not (rule and top <= rect[1] <= bottom + CLOSING_RULE_REACH * line_height):
            continue
        if _invisible(drawing):
            geometry.backgrounds.append(rect)
            continue
        if rule:
            geometry.rules.append(rect)
        elif height > RULE_MAX_THICKNESS * em and width > RULE_MAX_THICKNESS * em:
            pieces.append(rect)
    if with_tables:
        geometry.tables = [as_rect(table.bbox) for table in pdf_page.find_tables(paths=paths).tables]
    geometry.shapes = [
        _with_labels(cluster, page, metrics)
        for cluster in cluster_rects(pieces, SAME_ROW * line_height)
        if cluster[3] - cluster[1] >= FIGURE_MIN_HEIGHT * line_height
        and cluster[2] - cluster[0] >= FIGURE_MIN_WIDTH * em
    ]
    geometry.pieces = sorted(set(pieces))
    geometry.images = sorted(set(geometry.images))
    geometry.rules.sort()
    geometry.joined = sorted(
        join_rules(geometry.rules, RULE_MAX_THICKNESS * em, RULE_ALIGNMENT * em), key=lambda rule: rule[1]
    )
    if with_tables:
        geometry.ruled = _ruled_regions(geometry.joined, page, metrics)
    return geometry


def _invisible(drawing: dict[str, Any]) -> bool:
    """A white area without an outline: the background of a plot, which may reach over the caption or its neighbour."""
    fill = drawing.get("fill")
    return drawing.get("type") == "f" and fill is not None and min(fill) >= WHITE


def under_panels(caption: Rect, ruled: list[Rect], page: Page, metrics: Metrics) -> Rect | None:
    """The region of a table printed in parts: '(a) ...' stands between its caption and its rules, and every further
    part is opened by its own panel title right below the part before."""
    titles = sorted((line for line in page.body_lines() if PANEL_RE.match(line.text)), key=lambda line: line.y0)
    reach, region, foot = CAPTION_REGION * metrics.line_height, None, caption[3]
    for title in titles:
        if not 0 <= title.y0 - foot <= reach:
            continue
        below = [r for r in ruled if 0 <= r[1] - title.y1 <= reach and r[0] <= (title.x0 + title.x1) / 2 <= r[2]]
        if not below:
            break
        part = union(line_box(title), min(below, key=lambda r: r[1]))
        region = part if region is None else union(region, part)
        foot = part[3]
    return region


def owns_region(caption: Line, drawing: Rect, page: Page, metrics: Metrics) -> bool:
    """True when a drawing ends right above a caption, in the caption's column."""
    gap = caption.y0 - drawing[3]
    left, right = column_range(page, caption.column)
    return (
        left <= (drawing[0] + drawing[2]) / 2 <= right
        and -metrics.line_height <= gap <= CAPTION_REGION * metrics.line_height
    )


def on_background(caption: Rect, backgrounds: list[Rect], metrics: Metrics) -> Rect | None:
    """The white area a plot was painted on, cut at its caption: thin bars and lines form no region of their own."""
    reach, x = CAPTION_REGION * metrics.line_height, (caption[0] + caption[2]) / 2
    fitting = [
        (b[0], b[1], b[2], min(b[3], caption[1]))
        for b in backgrounds
        if b[0] <= x <= b[2]
        and abs(b[3] - caption[1]) <= reach
        and caption[1] - b[1] >= FIGURE_MIN_HEIGHT * metrics.line_height
    ]
    return max(fitting, key=lambda b: (b[2] - b[0]) * (b[3] - b[1])) if fitting else None


def image_before(caption: Line, images: list[Rect], page: Page, metrics: Metrics) -> Rect | None:
    """The picture of a caption that opens a text column: the text flow left it at the foot of the column before."""
    body = page.body_lines()
    if caption.column != 1 or any(line.column == 1 and line.y1 <= caption.y0 for line in body):
        return None
    foot = max((line.y1 for line in body if line.column == 0), default=0.0)
    left, right = column_range(page, 0)
    below = [r for r in images if r[1] >= foot - metrics.line_height and left <= (r[0] + r[2]) / 2 <= right]
    return max(below, key=lambda r: r[3]) if below else None


def _with_labels(region: Rect, page: Page, metrics: Metrics) -> Rect:
    """A drawing extended by the lines in smaller type next to it (axis labels, legends, sub-captions): each added line
    lies on the page, within a line height of the region and inside its width, and no caption label lies between
    it and the region (the region never grows into a caption)."""
    captions = [line for line in page.body_lines() if CAPTION_RE.match(line.text)]
    labels = [
        line
        for line in page.body_lines()
        if metrics.smaller(line.size) and 0 <= line.y0 and line.y1 <= page.height and line not in captions
    ]
    grown = region
    changed = True
    while changed:
        changed = False
        for line in labels:
            box = (line.x0, line.y0, line.x1, line.y1)
            if not grown[0] <= (line.x0 + line.x1) / 2 <= grown[2] or centre_inside(box, grown):
                continue
            low, high = min(grown[3], box[1]), max(grown[1], box[3])
            blocked = any(
                grown[0] <= (c.x0 + c.x1) / 2 <= grown[2]
                and (grown[3] <= c.y0 <= box[3] or box[1] <= c.y1 <= grown[1] or low <= c.y0 <= high)
                for c in captions
            )
            if not blocked and is_near(grown, box, metrics.line_height):
                grown = union(grown, box)
                changed = True
    return grown


def _ruled_regions(joined: list[Rect], page: Page, metrics: Metrics) -> list[Rect]:
    """Regions between aligned horizontal rules (booktabs tables): rules with the same ends are grouped from top to
    bottom, and a group is split where a caption lies between two rules."""
    align = RULE_ALIGNMENT * metrics.body_size
    captions = [line for line in page.body_lines() if CAPTION_RE.match(line.text)]
    groups: list[list[Rect]] = []
    for rule in sorted(joined, key=lambda r: r[1]):
        for group in groups:
            last = group[-1]
            if (
                abs(rule[0] - last[0]) <= align
                and abs(rule[2] - last[2]) <= align
                and not any(
                    last[3] < line.y0 and line.y1 < rule[1] and last[0] - align <= line.x0 <= last[2]
                    for line in captions
                )
            ):
                group.append(rule)
                break
        else:
            groups.append([rule])
    return [
        (min(r[0] for r in group), group[0][1], max(r[2] for r in group), group[-1][3])
        for group in groups
        if len(group) >= 2
    ]


def whole_figure(caption: Rect, chosen: Rect | None, found: Geometry, page: Page, metrics: Metrics) -> Rect | None:
    """All that is drawn between a caption and the running text or caption above it: the panels of one figure, its
    boxes and arrows, and their labels. None when nothing (more) is drawn there, the figure lies below its caption, or
    another caption stands beside this one (the drawings above cannot be told apart)."""
    if chosen is not None and chosen[1] >= caption[1]:
        return None
    tolerance = SAME_ROW * metrics.line_height
    drawn = [*found.pieces, *found.images]
    body = [line for line in page.body_lines() if line.y0 < caption[3] and not centre_inside(line_box(line), caption)]
    column = column_range(page, next((ln.column for ln in page.body_lines() if ln.y0 == caption[1]), -1))
    left, right = min(column[0], caption[0]), max(column[1], caption[2])
    if len({line.column for line in page.body_lines()} - {-1}) <= 1:  # one column: a figure may be wider than the text
        left, right = 0.0, page.width
    if chosen is not None:
        left, right = min(left, chosen[0]), max(right, chosen[2])
    labels: list[Rect] = []
    top = 0.0
    for line in body:
        box = line_box(line)
        if not left <= (box[0] + box[2]) / 2 <= right:
            continue
        titled = CAPTION_RE.match(line.text) is not None
        if titled and box[3] > caption[1] + tolerance:
            return None
        if box[3] > caption[1] + tolerance:
            continue
        prose = len(PROSE_WORD_RE.findall(line.text)) >= FIGURE_PROSE_WORDS and not metrics.smaller(line.size)
        if titled or (prose and not any(centre_inside(box, part) for part in drawn)):
            top = max(top, box[3])
        else:
            labels.append(box)
    parts = [
        part
        for part in drawn
        if part[1] >= top - tolerance and part[3] <= caption[1] + tolerance and left <= (part[0] + part[2]) / 2 <= right
    ]
    if not parts:
        return None
    region = parts[0]
    for part in parts[1:]:
        region = union(region, part)
    if (
        region[3] - region[1] < FIGURE_MIN_HEIGHT * metrics.line_height
        or region[2] - region[0] < FIGURE_MIN_WIDTH * metrics.body_size
        or caption[1] - region[3] > FIGURE_CAPTION_REACH * metrics.line_height
    ):
        return None
    for box in sorted(
        labels, key=lambda label: label[1]
    ):  # last lines of the caption or paragraph above, one right below the other
        if box[3] <= region[1] + tolerance and top > 0 and top - tolerance <= box[1] <= top + metrics.line_height / 2:
            top = box[3]
    for box in sorted(labels, key=lambda label: -label[3]):
        reach = (1 if box[3] <= region[1] else 2) * metrics.line_height
        if box[1] >= top - tolerance and is_near(region, box, reach):
            region = union(region, box)
    return region if chosen is None else union(region, chosen)


def nearest_region(
    caption: Rect, options: list[tuple[str, str, Rect]], x_range: tuple[float, float], metrics: Metrics
) -> tuple[str, str, Rect] | None:
    """The region closest above or below the caption, in the caption's column or spanning the caption (a page-wide
    table under a caption set in one column)."""
    lowest, highest = -SAME_ROW * metrics.line_height, CAPTION_REGION * metrics.line_height
    align = RULE_ALIGNMENT * metrics.body_size
    best: tuple[float, int, tuple[str, str, Rect]] | None = None
    for option in options:
        rect = option[2]
        crosses_column = rect[0] < x_range[1] - align < x_range[1] + align < rect[2] or (
            rect[0] < x_range[0] - align < x_range[0] + align < rect[2]
        )
        if not (x_range[0] <= (rect[0] + rect[2]) / 2 <= x_range[1] or crosses_column):
            continue
        for distance, preference in ((caption[1] - rect[3], 0), (rect[1] - caption[3], 1)):
            if lowest <= distance <= highest and (best is None or (distance, preference) < (best[0], best[1])):
                best = (distance, preference, option)
    return best[2] if best else None
