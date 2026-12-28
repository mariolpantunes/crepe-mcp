"""Rectangles on a page: overlaps, clusters, joined rules, and the rows and columns that lines form."""

from __future__ import annotations

from typing import Any

from crepe_mcp.reader.document import Line, Page

Rect = tuple[float, float, float, float]


def as_rect(values: Any) -> Rect:
    x0, y0, x1, y1 = (round(float(v), 2) for v in values)
    return (x0, y0, x1, y1)


def union(a: Rect, b: Rect) -> Rect:
    return (min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]))


def is_near(a: Rect, b: Rect, pad: float) -> bool:
    return a[0] - pad <= b[2] and b[0] - pad <= a[2] and a[1] - pad <= b[3] and b[1] - pad <= a[3]


def centre_inside(inner: Rect, outer: Rect) -> bool:
    x, y = (inner[0] + inner[2]) / 2, (inner[1] + inner[3]) / 2
    return outer[0] <= x <= outer[2] and outer[1] <= y <= outer[3]


def line_box(line: Line) -> Rect:
    return (line.x0, line.y0, line.x1, line.y1)


def cluster_rects(rects: list[Rect], pad: float) -> list[Rect]:
    clusters: list[Rect] = []
    for rect in sorted(rects):
        merged = rect
        changed = True
        while changed:
            changed = False
            for other in list(clusters):
                if is_near(merged, other, pad):
                    clusters.remove(other)
                    merged = union(merged, other)
                    changed = True
        clusters.append(merged)
    return sorted(clusters)


def join_rules(rules: list[Rect], thickness: float, gap: float) -> list[Rect]:
    """Rules drawn in pieces joined: pieces on one line (tops within the rule thickness) that follow each other with at
    most `gap` between them. Parallel lines closer than a text row (plot grids) stay apart."""
    lines: list[list[Rect]] = []
    for rule in sorted(rules, key=lambda r: r[1]):
        if lines and rule[1] - lines[-1][0][1] <= thickness:
            lines[-1].append(rule)
        else:
            lines.append([rule])
    joined: list[Rect] = []
    for line in lines:
        start = len(joined)
        for piece in sorted(line):
            if len(joined) > start and piece[0] <= joined[-1][2] + gap:
                joined[-1] = union(joined[-1], piece)
            else:
                joined.append(piece)
    return joined


def column_range(page: Page, column: int) -> tuple[float, float]:
    lines = page.body_lines()
    selected = [line for line in lines if column == -1 or line.column == column] or lines
    if not selected:
        return (0.0, page.width)
    return (min(line.x0 for line in selected), max(line.x1 for line in selected))


def text_rows(lines: list[Line], tolerance: float) -> list[str]:
    rows: list[list[Line]] = []
    for line in sorted(lines, key=lambda line: ((line.y0 + line.y1) / 2, line.x0)):
        centre = (line.y0 + line.y1) / 2
        if rows and abs(centre - (rows[-1][0].y0 + rows[-1][0].y1) / 2) <= tolerance:
            rows[-1].append(line)
        else:
            rows.append([line])
    return [" ".join(line.text for line in sorted(row, key=lambda line: line.x0)) for row in rows]
