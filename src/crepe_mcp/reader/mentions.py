"""Citations of numbered items in text and captions, resolved within the same submission part."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

from crepe_mcp.reader.indexes import (
    EQUATION_NUMBER,
    LABEL_NUMBER,
    STATEMENT_KINDS,
    Paragraph,
)

if TYPE_CHECKING:
    from crepe_mcp.reader.assets import Asset

# A citation names one item or a list of them: 'Fig. 3', 'Figs. 3 and 4', 'Tables 1-3', 'Eqs. (5)-(7)'
_ITEM = rf"\(?{LABEL_NUMBER}\)?"

_LIST = rf"({_ITEM}(?:\s*(?:,|and|&|or|–|-|to)\s*{_ITEM})*)"

MENTION_RES = {
    "figure": re.compile(rf"\bFig(?:ure)?s?\.?\s*{_LIST}", re.IGNORECASE),
    "table": re.compile(rf"\bTables?\s+{_LIST}", re.IGNORECASE),
    "algorithm": re.compile(rf"\bAlgorithms?\s+{_LIST}", re.IGNORECASE),
    "listing": re.compile(rf"\bListings?\s+{_LIST}", re.IGNORECASE),
    "equation": re.compile(
        rf"\b(?:Eqs?\.|Equations?)\s*(\({EQUATION_NUMBER}\)(?:\s*(?:,|and|&|or|–|-|to)\s*\({EQUATION_NUMBER}\))*)",
        re.IGNORECASE,
    ),
    **{kind: re.compile(rf"\b{kind}s?\s+{_LIST}", re.IGNORECASE) for kind in STATEMENT_KINDS},
}

ROMAN_VALUES = {"I": 1, "V": 5, "X": 10}

BARE_EQUATION_RE = re.compile(r"\((\d{1,3})\)")

CITATION_RANGE_RE = re.compile(r"\[(\d{1,4})\]\s*[-–]\s*\[(\d{1,4})\]")

CITATION_RE = re.compile(r"\[(\d{1,4}(?:\s*[-–,]\s*\d{1,4})*)\]")


@dataclass
class Mention:
    asset: str
    paragraph: int
    page: int
    text: str
    strength: str
    segment: int = 0


def item_number(value: str) -> str:
    """Canonical item number: 'iv' -> 'IV', '03' -> '3', '3.2' -> '3.2', 'S.3' / 's 3' -> 'S3', and the letter of
    a part written any of the printed ways, '5(a)' / '5.(b)' / '5A' -> '5a'."""
    value = value.strip()
    suffix = ""
    part = re.search(r"\.?\s?\(?([A-Za-z])\)?$", value)
    if part and not re.fullmatch(r"[IVXivx]+", value):
        suffix = part.group(1).lower()
        value = value[: part.start()].strip()
    if re.fullmatch(r"[IVXivx]+", value):
        return value.upper() + suffix
    prefix = re.match(r"^([A-Za-z])\.?\s?(?=\d)", value)
    digits = value[prefix.end() :] if prefix else value
    return (prefix.group(1).upper() if prefix else "") + ".".join(str(int(part)) for part in digits.split(".")) + suffix


def _roman_value(value: str) -> int:
    total = 0
    for char, following in zip(value, [*value[1:], ""], strict=True):
        worth = ROMAN_VALUES[char]
        total += -worth if following and ROMAN_VALUES[following] > worth else worth
    return total


def _roman(number: int) -> str:
    out = ""
    for worth, symbol in ((10, "X"), (9, "IX"), (5, "V"), (4, "IV"), (1, "I")):
        while number >= worth:
            out, number = out + symbol, number - worth
    return out


def _item_numbers(listing: str) -> list[str]:
    """Numbers named by a citation list: '3 and 4' -> 3, 4; '1–3' -> 1, 2, 3; 'I-III' -> I, II, III; 'S.1–S.3' ->
    S1, S2, S3; '6(a) and 6(b)' -> 6a, 6b. Ranges longer than 20 items are not expanded."""
    tokens = re.findall(rf"{LABEL_NUMBER}|–|-|to", listing)
    numbers: list[str] = []
    in_range = False
    for token in tokens:
        if token in ("–", "-", "to"):
            in_range = bool(numbers)
            continue
        number = item_number(token)
        if in_range:
            numbers.extend(_between(numbers[-1], number))
            in_range = False
        numbers.append(number)
    return list(dict.fromkeys(numbers))


def _between(start: str, end: str) -> list[str]:
    """Item numbers strictly between two numbers of the same form (roman, or an optional letter and an integer)."""
    if re.fullmatch(r"[IVX]+", start) and re.fullmatch(r"[IVX]+", end):
        low, high = _roman_value(start), _roman_value(end)
        return [_roman(n) for n in range(low + 1, high)] if 0 < high - low <= 20 else []
    first, last = re.fullmatch(r"([A-Z]?)(\d+)", start), re.fullmatch(r"([A-Z]?)(\d+)", end)
    if not first or not last or first.group(1) != last.group(1):
        return []
    low, high = int(first.group(2)), int(last.group(2))
    return [f"{first.group(1)}{n}" for n in range(low + 1, high)] if 0 < high - low <= 20 else []


def _expand(spec: str, highest: int) -> list[str]:
    """Numbers of a citation such as '3, 5-7'; a range is expanded only when it stays within the reference list."""
    numbers: list[int] = []
    for part in re.split(r"\s*,\s*", spec):
        bounds = [int(bound) for bound in re.split(r"\s*[-–]\s*", part) if bound.isdigit()]
        if len(bounds) == 2 and bounds[0] < bounds[1] <= highest:
            numbers.extend(range(bounds[0], bounds[1] + 1))
        else:
            numbers.extend(bounds)
    return [str(n) for n in numbers]


def _cited(assets: dict[tuple[int, str], Asset], segment: int, asset_id: str) -> list[str]:
    """The asset an id names; when only the parts of an item are numbered, a citation of the whole item names
    every part of it ('Fig. 5' -> 'figure:5a' and 'figure:5b')."""
    if (segment, asset_id) in assets:
        return [asset_id]
    part = re.compile(rf"^{re.escape(asset_id)}[a-z]$")
    return sorted(key[1] for key in assets if key[0] == segment and part.match(key[1]))


def find_mentions(
    paragraphs: list[Paragraph], assets: dict[tuple[int, str], Asset], segment_of_page: dict[int, int]
) -> list[Mention]:
    """Citations resolved within the paragraph's own submission part."""
    owned: dict[int, set[str]] = {}
    highest: dict[int, int] = {}
    for (segment, _), asset in assets.items():
        owned.setdefault(asset.paragraph, set()).add(asset.id)
        if asset.kind == "reference":
            highest[segment] = max(highest.get(segment, 0), int(asset.number))
    mentions: list[Mention] = []
    seen: set[tuple[int, str, int]] = set()
    for paragraph in paragraphs:
        if paragraph.kind not in ("text", "caption"):
            continue
        mine = owned.get(paragraph.id, set())
        segment = segment_of_page.get(paragraph.page, 0)
        equation_numbers = {a.number for (s, _), a in assets.items() if s == segment and a.kind == "equation"}

        def record(
            asset_id: str,
            text: str,
            strength: str,
            paragraph: Paragraph = paragraph,
            mine: set[str] = mine,
            segment: int = segment,
        ) -> None:
            for cited in _cited(assets, segment, asset_id):
                if cited not in mine and (segment, cited, paragraph.id) not in seen:
                    seen.add((segment, cited, paragraph.id))
                    mentions.append(Mention(cited, paragraph.id, paragraph.page, text, strength, segment))

        for kind, pattern in MENTION_RES.items():
            for match in pattern.finditer(paragraph.text):
                for number in _item_numbers(match.group(1)):
                    record(f"{kind}:{number}", match.group(0), "strong")
        for match in CITATION_RANGE_RE.finditer(paragraph.text):
            for number in _expand(f"{match.group(1)}-{match.group(2)}", highest.get(segment, 0)):
                record(f"reference:{number}", match.group(0), "strong")
        for match in CITATION_RE.finditer(paragraph.text):
            for number in _expand(match.group(1), highest.get(segment, 0)):
                record(f"reference:{number}", match.group(0), "strong")
        for match in BARE_EQUATION_RE.finditer(paragraph.text):
            number = item_number(match.group(1))
            if number in equation_numbers:
                record(f"equation:{number}", match.group(0), "weak")
    return mentions
