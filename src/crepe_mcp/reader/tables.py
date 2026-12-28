"""Text of a table region as Markdown or as words with their spacing, also over a page break."""

from __future__ import annotations

import statistics
from bisect import bisect_left, bisect_right
from collections.abc import Callable
from typing import Any

import pymupdf as fitz

from crepe_mcp.reader.boxes import Rect, as_rect, centre_inside, is_near, join_rules, text_rows
from crepe_mcp.reader.document import Line, Page
from crepe_mcp.reader.equations import diagonal
from crepe_mcp.reader.heuristics import (
    RULE_ALIGNMENT,
    RULE_MAX_THICKNESS,
    RULE_MIN_LENGTH,
    SAME_ROW,
    Metrics,
)


def table_run(
    page: int,
    region: Rect,
    rules: Callable[[int], list[Rect]],
    captions: Callable[[int], list[Line]],
    block: Callable[[int], tuple[float, float]],
    last: int,
    align: float,
) -> list[tuple[int, Rect]]:
    """The pages and regions one table covers. Its rules are its limit, not the page: the table ends at its last
    rule, and when no further rule of its own follows on the page, it carries on wherever the next page opens with
    rules with the same ends and no caption stands between the two. Booktabs' three rules and a table ruled on
    every row behave alike, since both simply end at their last rule. A page the table carries on past holds rows
    below its last rule, so that part reaches the foot of the page's text."""

    def mine(rule: Rect) -> bool:
        return abs(rule[0] - region[0]) <= align and abs(rule[2] - region[2]) <= align

    parts = [(page, region)]
    while page < last:
        if any(rule[1] > region[3] + align and mine(rule) for rule in rules(page)):
            break  # the table closed with a further rule of its own on this page
        following = rules(page + 1)
        if not following or not mine(following[0]):
            break  # the next page does not open with this table's rules
        if any(line.y0 > region[3] for line in captions(page)) or any(
            line.y1 < following[0][3] for line in captions(page + 1)
        ):
            break  # a caption between the two starts another item
        run = [following[0]]
        for rule in following[1:]:
            if not mine(rule) or any(run[-1][3] < line.y0 and line.y1 < rule[1] for line in captions(page + 1)):
                break
            run.append(rule)
        parts[-1] = (page, (region[0], region[1], region[2], block(page)[1]))
        page += 1
        region = (min(rule[0] for rule in run), block(page)[0], max(rule[2] for rule in run), run[-1][3])
        parts.append((page, region))
        if len(run) < len(following):
            break  # rules of another item follow on this page, so the table closed on it
    return parts


def merge_tables(parts: list[tuple[str, str]]) -> tuple[str, str]:
    """One table out of the parts of a run. A continuation carries no heading, so the rule under its first row is
    dropped and every row of it follows the rows of the part before."""
    texts = [(text, fmt) for text, fmt in parts if text.strip()]
    if not texts:
        return "", "text"
    merged = [texts[0][0]]
    for text, _ in texts[1:]:
        lines = text.split("\n")
        if len(lines) >= 2 and lines[0].startswith("|") and set(lines[1].strip()) <= set("|-"):
            lines = [lines[0], *lines[2:]]
        merged.append("\n".join(lines))
    return "\n".join(merged), "markdown" if all(fmt == "markdown" for _, fmt in texts) else "text"


def _bands(words: list[Any], same_row: float) -> list[list[Any]]:
    """Words grouped into text lines by their vertical centre."""
    bands: list[list[Any]] = []
    for w in sorted(words, key=lambda w: (w[1] + w[3]) / 2):
        centre = (w[1] + w[3]) / 2
        if bands and centre - (bands[-1][0][1] + bands[-1][0][3]) / 2 <= same_row:
            bands[-1].append(w)
        else:
            bands.append([w])
    return bands


def _table_grid(table: Any, words: list[Any], touch: float, same_row: float) -> list[list[str]]:
    """Cell texts of a detected table, rebuilt from the page words. A column boundary is dropped when it cuts through
    words in more rows than it separates words (it splits one column). A detected row is split into one row per text
    line when most of its filled columns hold one same number of lines (rows set without rules between them); cells
    wrapped over different numbers of lines stay whole. A row whose first cell is empty and whose text continues a
    sentence (lower case) belongs to the row above."""
    edges = sorted({round(x, 1) for row in table.rows for cell in row.cells if cell for x in (cell[0], cell[2])})
    if len(edges) < 3:
        return []
    detected = [[w for w in words if row.bbox[1] <= (w[1] + w[3]) / 2 <= row.bbox[3]] for row in table.rows]

    def keeps(x: float) -> bool:
        cut = sum(1 for line in rows if any(w[0] + touch < x < w[2] - touch for w in line))
        split = sum(
            1
            for line in rows
            if not any(w[0] + touch < x < w[2] - touch for w in line)
            and any(w[2] <= x for w in line)
            and any(w[0] >= x for w in line)
        )
        return cut <= split

    rows = detected
    bounds = [edges[0], *(x for x in edges[1:-1] if keeps(x)), edges[-1]]

    def column_of(w: Any) -> int:
        centre = (w[0] + w[2]) / 2
        return next((i for i in range(len(bounds) - 1) if centre <= bounds[i + 1]), len(bounds) - 2)

    rows = []
    for line in detected:
        bands = _bands(line, same_row)
        columns = {column_of(w) for w in line}
        lines_in = [sum(1 for band in bands if any(column_of(w) == column for w in band)) for column in columns]
        several = [count for count in lines_in if count > 1]
        stacked = max((several.count(count) for count in several), default=0)
        rows.extend(bands if stacked * 2 > len(columns) else [line])
    grid: list[list[str]] = []
    for line in rows:
        cells: list[list[str]] = [[] for _ in range(len(bounds) - 1)]
        for w in sorted(line, key=lambda w: (w[5], w[6], w[0])):
            cells[column_of(w)].append(str(w[4]))
        texts = [" ".join(cell) for cell in cells]
        if not any(texts):
            continue
        continues = not texts[0] and all(not cell or cell[0].islower() for cell in texts[1:])
        if grid and continues:
            grid[-1] = [" ".join(part for part in (old, new) if part) for old, new in zip(grid[-1], texts, strict=True)]
        else:
            grid.append(texts)
    keep = [i for i in range(len(bounds) - 1) if any(row[i] for row in grid)]
    return [[row[i] for i in keep] for row in grid]


def _markdown(grid: list[list[str]]) -> str:
    rows = [[cell.replace("|", "\\|") for cell in row] for row in grid]
    lines = ["| " + " | ".join(rows[0]) + " |", "|" + "---|" * len(rows[0])]
    return "\n".join(lines + ["| " + " | ".join(row) + " |" for row in rows[1:]])


def _word_spacing(words: list[Any], region: Rect, em: float) -> float:
    """Word spacing of the region's type: the median space between consecutive words of one text line outside the
    region, scaled by the ratio of the median word heights inside and outside it (spacing grows with the type size)."""
    lines: dict[tuple[int, int], list[Any]] = {}
    inside: list[float] = []
    outside: list[float] = []
    for w in words:
        if centre_inside((w[0], w[1], w[2], w[3]), region):
            inside.append(w[3] - w[1])
        else:
            lines.setdefault((w[5], w[6]), []).append(w)
            outside.append(w[3] - w[1])
    gaps = [
        b[0] - a[2]
        for line in lines.values()
        for a, b in zip(sorted(line, key=lambda w: w[0]), sorted(line, key=lambda w: w[0])[1:], strict=False)
        if b[0] > a[2]
    ]
    spacing = statistics.median(gaps) if gaps else 0.25 * em
    return spacing * statistics.median(inside) / statistics.median(outside) if inside and outside else spacing


def _horizontal_rules(drawings: list[Any], thickness: float) -> list[tuple[float, float, float]]:
    """(y, x0, x1) of the thin horizontal rules, with rules drawn as touching segments on one line joined."""
    pieces = [as_rect(r) for r in drawings if r.height <= thickness]
    return [(r[1], r[0], r[2]) for r in join_rules(pieces, thickness, thickness)]


_Row = tuple[float, list[tuple[float, float, str]]]  # vertical centre and the (x0, x1, text) phrases of a text row


def _numeric(text: str) -> bool:
    """A cell of numbers: digits with decimal marks, signs, ±, ×, % and brackets only."""
    return any(ch.isdigit() for ch in text) and all(ch.isdigit() or ch in ".,±×%−-+()[] " for ch in text)


def _phrase_panels(
    words: list[Any],
    region: Rect,
    rules: list[tuple[float, float, float]],
    joint: float,
    same_row: float,
    align: float,
    touch: float,
) -> list[tuple[str, list[list[str]]]]:
    """Table cells from phrases (words closer than `joint`, split at column edges: where most rows start a word and
    some row leaves a wider space before it), per panel: a centred row of one phrase with a rule above
    and below it titles the panel that follows when the next row is a header (no numeric cell), and each panel gets
    its own columns and header; before data rows it is a section label of the same grid."""
    inside = [w for w in words if centre_inside((w[0], w[1], w[2], w[3]), region)]
    ordered = [sorted(band, key=lambda w: w[0]) for band in _bands(inside, same_row)]
    starts = sorted((w[0], index, w[2]) for index, band in enumerate(ordered) for w in band)
    lefts = [x for x, _, _ in starts]
    opened = {
        (w[0], index)
        for index, band in enumerate(ordered)
        for before, w in zip([None, *band], band, strict=False)
        if before is None or w[0] - before[2] > joint
    }

    def column_edge(x: float) -> bool:
        # the left edge of a column of left-aligned text: most rows start a word there, most of those words open a
        # phrase (after a wide space or at the row start), and most opening words end at different places (ragged
        # text, unlike a column of equal-width numbers)
        there = starts[bisect_left(lefts, x - touch) : bisect_right(lefts, x + touch)]
        rows_there = {index for _, index, _ in there}
        opening = [(index, x1) for x0, index, x1 in there if (x0, index) in opened]
        ends = sorted(x1 for _, x1 in opening)
        distinct_ends = 1 + sum(1 for a, b in zip(ends, ends[1:], strict=False) if b - a > touch)
        return (
            len(rows_there) * 2 > len(ordered)
            and len({index for index, _ in opening}) * 2 > len(rows_there)
            and distinct_ends * 2 > len(ends)
        )

    rows: list[tuple[float, list[tuple[float, float, str]]]] = []
    for band in ordered:
        groups: list[list[Any]] = []
        for w in band:
            gap = w[0] - groups[-1][-1][2] if groups else 0.0
            if groups and gap <= joint and not (gap > 0 and column_edge(w[0])):
                groups[-1].append(w)
            else:
                groups.append([w])
        centre = statistics.median((w[1] + w[3]) / 2 for w in band)
        rows.append((centre, [(g[0][0], max(w[2] for w in g), " ".join(str(w[4]) for w in g)) for g in groups]))
    centre_x = (region[0] + region[2]) / 2
    panels: list[tuple[str, list[_Row]]] = [("", [])]
    for index, (centre, phrases) in enumerate(rows):
        x0, x1, text = phrases[0]
        titles = (
            len(phrases) == 1
            and 0 < index < len(rows) - 1
            and abs((x0 + x1) / 2 - centre_x) <= align
            and any(rows[index - 1][0] < y < centre for y, _, _ in rules)
            and any(centre < y < rows[index + 1][0] for y, _, _ in rules)
            and not any(_numeric(cell) for _, _, cell in rows[index + 1][1])
        )
        if titles:
            panels.append((text, []))
        else:
            panels[-1][1].append((centre, phrases))
    return [
        (title, _panel_grid(panel, [rule for rule in rules if panel[0][0] < rule[0] < panel[-1][0]], align))
        for title, panel in panels
        if panel
    ]


def _panel_grid(rows: list[_Row], rules: list[tuple[float, float, float]], align: float) -> list[list[str]]:
    """Columns are the merged horizontal extents of the phrases of the body rows (a row of one phrase votes unless it
    spans columns); the header ends at the first rule across the table (the next one when the rows above hold only
    group labels) and its rows collapse into one. A phrase of the last header row heads the column it overlaps most;
    a phrase above it heads every column it overlaps, or every column under the rule drawn beneath it."""
    if len(rows) < 2:
        return []
    widest = max((x1 - x0 for _, x0, x1 in rules), default=0.0)
    top_rows = 1
    for y, x0, x1 in rules:
        if x1 - x0 < widest - align:
            continue
        top_rows = max(1, sum(1 for centre, _ in rows if centre < y))
        if any(len(phrases) > 1 for _, phrases in rows[:top_rows]):
            break
    else:
        top_rows = 1
    header, body = rows[:top_rows], rows[top_rows:]

    def merged(phrases: list[tuple[float, float, str]]) -> list[list[float]]:
        extents: list[list[float]] = []
        for x0, x1, _ in sorted(phrases):
            if extents and x0 <= extents[-1][1]:
                extents[-1][1] = max(extents[-1][1], x1)
            else:
                extents.append([x0, x1])
        return extents

    full = [phrase for _, phrases in body if len(phrases) > 1 for phrase in phrases]
    lone = [phrases[0] for _, phrases in body if len(phrases) == 1]
    spans = merged(full)
    spans = merged(full + [p for p in lone if sum(1 for s0, s1 in spans if min(p[1], s1) > max(p[0], s0)) <= 1])
    if len(spans) < 2 or not body:
        return []

    def overlapped(x0: float, x1: float) -> list[int]:
        return [i for i, (s0, s1) in enumerate(spans) if min(x1, s1) - max(x0, s0) > 0]

    def nearest(x0: float, x1: float) -> int:
        centre = (x0 + x1) / 2
        return min(
            range(len(spans)),
            key=lambda i: (
                0 if spans[i][0] <= centre <= spans[i][1] else min(abs(centre - spans[i][0]), abs(centre - spans[i][1]))
            ),
        )

    def under_rule(level: int, x0: float, x1: float) -> tuple[float, float]:
        if level + 1 >= len(header):
            return x0, x1
        centre, below = header[level][0], header[level + 1][0]
        for y, r0, r1 in rules:
            alone = [p for p in header[level][1] if r0 <= (p[0] + p[1]) / 2 <= r1]
            if centre < y < below and len(alone) == 1 and r0 <= (x0 + x1) / 2 <= r1:
                return r0, r1
        return x0, x1

    def widest_overlap(x0: float, x1: float) -> list[int]:
        columns = overlapped(x0, x1)
        if not columns:
            return [nearest(x0, x1)]
        return [max(columns, key=lambda i: min(x1, spans[i][1]) - max(x0, spans[i][0]))]

    head = [""] * len(spans)
    for level, (_, phrases) in enumerate(header):
        labels = level == len(header) - 1
        for phrase_x0, phrase_x1, text in phrases:
            x0, x1 = under_rule(level, phrase_x0, phrase_x1)
            for column in widest_overlap(x0, x1) if labels else overlapped(x0, x1) or [nearest(x0, x1)]:
                head[column] = f"{head[column]} {text}".strip()
    grid = [head]
    for _, phrases in body:
        cells = [""] * len(spans)
        for x0, x1, text in phrases:
            column = nearest(x0, x1)
            cells[column] = f"{cells[column]} {text}".strip()
        grid.append(cells)
    return _repair_rows(grid)


def _repair_rows(grid: list[list[str]]) -> list[list[str]]:
    """Join rows that belong together: a wrapped first cell joins the row below it, a row of text continuing the
    unfinished cells above it (empty first cell), and a sparse row filling only cells empty in the row above (a label
    set between rows) joins that row."""
    out = [grid[0]]
    body = grid[1:]
    index = 0
    while index < len(body):
        row = body[index]
        filled = [i for i, cell in enumerate(row) if cell]
        after = body[index + 1] if index + 1 < len(body) else None
        if filled == [0] and after is not None and after[0] and sum(1 for cell in after if cell) > 1:
            body[index + 1] = [f"{row[0]} {after[0]}", *after[1:]]
            index += 1
            continue
        previous = out[-1] if len(out) > 1 else None
        if previous is not None and not row[0] and filled:
            continues = all(
                previous[i] and previous[i][-1].isalpha() and not previous[i].endswith((".", ":", ";", "?", "!"))
                for i in filled
            )
            complementary = len(filled) * 2 <= len(row) and all(not previous[i] for i in filled)
            if continues or complementary:
                out[-1] = [f"{old} {new}".strip() for old, new in zip(previous, row, strict=True)]
                index += 1
                continue
        out.append(row)
        index += 1
    keep = [i for i in range(len(out[0])) if any(r[i] for r in out)]
    return [[r[i] for i in keep] for r in out]


def _content_words(pdf_page: Any) -> list[Any]:
    """The words of a page without those of diagonal lines: a watermark ("For Review Only") crosses the table cells
    and would fill the gaps that separate the columns."""
    marks = {
        (block["number"], index)
        for block in pdf_page.get_text("dict", flags=fitz.TEXTFLAGS_WORDS)["blocks"]
        for index, line in enumerate(block.get("lines", []))
        if diagonal(line)
    }
    return [word for word in pdf_page.get_text("words") if (word[5], word[6]) not in marks]


def table_text(
    pdf_page: Any, region: Rect, page: Page, metrics: Metrics, page_drawings: list[dict[str, Any]] | None = None
) -> tuple[str, str, str]:
    """(content, format, strategy) of a table region as plain Markdown. Cells come from phrases of the region's
    words (spacing measured on the page); a table drawn with vertical rules or cell boxes keeps PyMuPDF's ruling-line
    cells when its rules separate at least as many columns as the phrases do."""
    em, row = metrics.body_size, SAME_ROW * metrics.line_height
    thickness = RULE_MAX_THICKNESS * em
    align = RULE_ALIGNMENT * em
    clip = fitz.Rect(region[0] - align, region[1] - row, region[2] + align, region[3] + row)
    words = _content_words(pdf_page)
    inside_region = (clip.x0, clip.y0, clip.x1, clip.y1)
    all_paths: list[dict[str, Any]] = pdf_page.get_drawings() if page_drawings is None else page_drawings
    drawings = [d["rect"] for d in all_paths if is_near(as_rect(d["rect"]), inside_region, 0)]
    vertical = [r for r in drawings if r.width <= thickness and r.height >= row * 2]
    boxes = [r for r in drawings if r.width > thickness and r.height > thickness]
    lines_grid: list[list[str]] = []
    if len(vertical) >= 3 or len(boxes) >= 3:
        best: tuple[int, list[list[str]]] | None = None
        for table in pdf_page.find_tables(clip=clip, strategy="lines", paths=all_paths).tables:
            grid = _table_grid(
                table, [w for w in words if centre_inside((w[0], w[1], w[2], w[3]), inside_region)], thickness, row
            )
            filled = sum(1 for line in grid for cell in line if cell)
            if len(grid) >= 2 and len(grid[0]) >= 2 and (best is None or filled > best[0]):
                best = (filled, grid)
        if best is not None:
            lines_grid = _repair_rows(best[1])
    inner = [
        rule
        for rule in _horizontal_rules(drawings, thickness)
        if rule[2] - rule[1] >= RULE_MIN_LENGTH * em and region[1] + row < rule[0] < region[3] - row
    ]
    joint = 2 * _word_spacing(words, inside_region, em)
    panels = _phrase_panels(words, inside_region, inner, joint, row, align, thickness)
    columns = max((len(grid[0]) for _, grid in panels if len(grid) >= 2), default=0)
    if lines_grid and len(lines_grid[0]) >= columns:
        return _markdown(lines_grid), "markdown", "lines"
    if columns >= 2:
        parts = []
        for title, grid in panels:
            table = (
                _markdown(grid)
                if len(grid) >= 2 and len(grid[0]) >= 2
                else "\n".join(" ".join(cell for cell in line if cell) for line in grid)
            )
            parts.append("\n".join(part for part in (title, table) if part))
        return "\n\n".join(part for part in parts if part), "markdown", "phrases"
    inside = [line for line in page.body_lines() if centre_inside((line.x0, line.y0, line.x1, line.y1), region)]
    return "\n".join(text_rows(inside, row)), "text", "rows"
