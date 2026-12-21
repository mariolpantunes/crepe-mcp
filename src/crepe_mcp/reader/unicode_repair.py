"""Repair of broken ToUnicode maps, applied to the open document before any text is extracted.

Some producers (seen with Aspose.PDF for Java and Cambria Math) map a glyph of a character outside the Basic
Multilingual Plane, such as a mathematical italic letter, to one half of its UTF-16 surrogate pair, or to U+0000.
Every text library then returns U+FFFD. The embedded font still knows which character each glyph draws, so those
entries are rebuilt from its character map. Only the document in memory changes, never the file.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pymupdf as fitz

# A destination of exactly one code unit that is half a surrogate pair, or NUL.
BROKEN = r"(?:[Dd][89A-Fa-f][0-9A-Fa-f]{2}|0000)"
HEX = r"<([0-9A-Fa-f]{1,4})>"
BFCHAR_RE = re.compile(rf"{HEX}\s*<({BROKEN})>")
BFCHAR_BLOCK_RE = re.compile(r"beginbfchar(.*?)endbfchar", re.DOTALL)
BFRANGE_BLOCK_RE = re.compile(r"beginbfrange(.*?)endbfrange", re.DOTALL)
BFRANGE_RE = re.compile(rf"{HEX}\s*{HEX}\s*<({BROKEN})>")
MAX_RANGE = 256  # a bfrange never spans more codes than one byte


def _utf16(codepoint: int) -> str:
    return chr(codepoint).encode("utf-16-be").hex().upper()


def repair_cmap(cmap: str, glyph_to_code: dict[int, int]) -> tuple[str, int]:
    """The CMap with its broken entries replaced where the font knows the glyph, and how many were replaced."""
    fixed = 0

    def target(code: str) -> str | None:
        found = glyph_to_code.get(int(code, 16))
        return None if found is None else _utf16(found)

    def entry(match: re.Match[str]) -> str:
        nonlocal fixed
        new = target(match.group(1))
        if new is None:
            return match.group(0)
        fixed += 1
        return f"<{match.group(1)}> <{new}>"

    cmap = BFCHAR_BLOCK_RE.sub(lambda block: f"beginbfchar{BFCHAR_RE.sub(entry, block.group(1))}endbfchar", cmap)

    added: list[str] = []

    def span(match: re.Match[str]) -> str:
        nonlocal fixed
        low, high = int(match.group(1), 16), int(match.group(2), 16)
        codes = [f"{c:04X}" for c in range(low, min(high, low + MAX_RANGE - 1) + 1)]
        found = [(code, new) for code in codes if (new := target(code)) is not None]
        if len(found) != len(codes):
            return match.group(0)
        fixed += len(found)
        added.extend(f"<{code}> <{new}>" for code, new in found)
        return ""

    cmap = BFRANGE_BLOCK_RE.sub(lambda block: f"beginbfrange{BFRANGE_RE.sub(span, block.group(1))}endbfrange", cmap)
    if added and "endcmap" in cmap:
        block = f"{len(added)} beginbfchar\n" + "\n".join(added) + "\nendbfchar\n"
        cmap = cmap.replace("endcmap", f"{block}endcmap", 1)
    return cmap, fixed


def _identity(doc: fitz.Document, xref: int) -> bool:
    """True when character codes are glyph ids: a Type0 Identity-H font without a CIDToGIDMap stream."""
    if doc.xref_get_key(xref, "Encoding")[1] != "/Identity-H":
        return False
    kind, value = doc.xref_get_key(xref, "DescendantFonts")
    if kind == "xref":
        value = doc.xref_object(int(value.split()[0]))
    found = re.search(r"(\d+) 0 R", value)
    if not found:
        return False
    return doc.xref_get_key(int(found.group(1)), "CIDToGIDMap")[0] != "xref"


def _repair_font(doc: fitz.Document, xref: int) -> int:
    kind, value = doc.xref_get_key(xref, "ToUnicode")
    if kind != "xref" or not _identity(doc, xref):
        return 0
    stream = int(value.split()[0])
    cmap = (doc.xref_stream(stream) or b"").decode("latin-1")
    if not re.search(rf"<{BROKEN}>", cmap):
        return 0
    extracted: Any = doc.extract_font(xref)  # (name, extension, type, font file)
    buffer = extracted[3]
    if not buffer:
        return 0
    font = fitz.Font(fontbuffer=buffer)
    glyphs = {font.has_glyph(code): code for code in font.valid_codepoints()}
    glyphs.pop(0, None)
    repaired, fixed = repair_cmap(cmap, glyphs)
    if fixed:
        doc.update_stream(stream, repaired.encode("latin-1"))
    return fixed


def repair(doc: fitz.Document) -> int:
    """Repair every font of the document; returns the number of map entries replaced. A font that cannot be read
    is left as it is."""
    seen: set[int] = set()
    fixed = 0
    for page_no in range(len(doc)):
        for font in doc.get_page_fonts(page_no, full=True):
            xref, subtype = font[0], font[2]
            if xref in seen or subtype != "Type0":
                continue
            seen.add(xref)
            try:
                fixed += _repair_font(doc, xref)
            except (RuntimeError, ValueError):
                continue
    return fixed


def open_pdf(path: str | Path) -> fitz.Document:
    """Open a PDF for text extraction, with its broken ToUnicode maps repaired in memory."""
    doc = fitz.open(str(path))
    repair(doc)
    return doc
