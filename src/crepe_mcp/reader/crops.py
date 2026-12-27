"""Cropped images of numbered items for models that can see images (rendered on request, never written to disk).

Whether images are attached, how many per paper and their size are the `images` settings of config.json.
"""

from __future__ import annotations

from pathlib import Path

import pymupdf as fitz

from crepe_mcp.reader.config import load_section


def settings() -> dict[str, int | bool]:
    """The images settings: enabled, budget (images per paper) and max_side (pixels), read on every call."""
    values = load_section("images")
    return {"enabled": bool(values["enabled"]), "budget": int(values["budget"]), "max_side": int(values["max_side"])}


PAGE_PADDING = 8.0  # points kept around the content of a trimmed page
MAX_PAGE_ZOOM = 3.0  # a page with little on it is not blown up beyond this


def page_png(pdf: Path, page: int, text_boxes: list[tuple[float, float, float, float]], max_side: int) -> bytes:
    """PNG of a page trimmed to its content: the given text boxes, its pictures and its drawings. Margins, running
    heads and proof line numbers would only cost resolution, which small print in a figure needs."""
    with fitz.open(str(pdf)) as doc:
        pdf_page = doc[page - 1]
        area = abs(pdf_page.rect)
        boxes = [fitz.Rect(box) for box in text_boxes]
        boxes += [fitz.Rect(info["bbox"]) for info in pdf_page.get_image_info()]
        # a drawing as large as the page is its background or frame, not content
        boxes += [
            box for drawing in (pdf_page.get_cdrawings() or []) if abs(box := fitz.Rect(drawing["rect"])) < 0.9 * area
        ]
        rect = fitz.Rect()
        for box in boxes:
            if not (box & pdf_page.rect).is_empty:
                rect |= box & pdf_page.rect
        if rect.is_empty:
            rect = pdf_page.rect
        pad = PAGE_PADDING
        rect = fitz.Rect(rect.x0 - pad, rect.y0 - pad, rect.x1 + pad, rect.y1 + pad) & pdf_page.rect
        zoom = min(max_side / max(rect.width, rect.height), MAX_PAGE_ZOOM)
        return pdf_page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), clip=rect, alpha=False).tobytes("png")


def crop_png(pdf: Path, page: int, bbox: tuple[float, float, float, float], max_side: int) -> bytes:
    """PNG of a page region, scaled so that its longest side is max_side pixels."""
    with fitz.open(str(pdf)) as doc:
        pdf_page = doc[page - 1]
        rect = fitz.Rect(bbox) & pdf_page.rect
        if rect.is_empty:
            raise ValueError(f"The region of this item lies outside page {page}.")
        zoom = max_side / max(rect.width, rect.height)
        pixmap = pdf_page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), clip=rect, alpha=False)
        return pixmap.tobytes("png")
