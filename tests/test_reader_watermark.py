"""Watermarks, hanging brackets, equations over several rows and repeated item numbers."""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pymupdf as fitz

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from crepe_mcp import server_reader  # noqa: E402
from crepe_mcp.reader import boxes, displays, equations, indexes, regions, tables  # noqa: E402
from crepe_mcp.reader.document import extract, measure  # noqa: E402
from crepe_mcp.reader.equations import Glyph, linear, rebuild  # noqa: E402


def watermark(page, text="For Review Only"):
    """Diagonal text across the page, as ScholarOne prints it on a proof."""
    at = fitz.Point(120, 300)
    page.insert_text(at, text, fontsize=40, morph=(at, fitz.Matrix(-54)))


def glyph(text, x, base=100.0, large=False, size=10.0):
    top = base if large else base - 7
    return Glyph(text, x, top, x + 5, top + 10, base, size, text.isalpha(), large)


class WatermarkTest(unittest.TestCase):
    def test_words_of_a_diagonal_line_are_dropped(self):
        with fitz.open() as doc:
            page = doc.new_page()
            page.insert_text((72, 90), "cell")
            page.insert_text((300, 400), "header", rotate=90)
            watermark(page)
            words = [word[4] for word in tables._content_words(page)]
        self.assertEqual(sorted(words), ["cell", "header"])

    def test_glyphs_of_a_diagonal_line_stay_out_of_an_equation(self):
        with fitz.open() as doc:
            page = doc.new_page()
            page.insert_text((72, 90), "xyz")
            watermark(page)
            found = equations.glyphs_in(page, (0, 0, 600, 800), [])
        self.assertEqual("".join(g.text for g in found), "xyz")

    def test_a_watermark_does_not_merge_table_columns(self):
        rows = [["Step", "Cost", "Weight"], *[[f"s{n}", str(30 + n), str(40 + n)] for n in range(12)]]
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {"CREPE_SCRATCH_BASE": folder}):
            doc = fitz.open()
            page = doc.new_page()
            page.insert_text((100, 280), "Table 1. Costs of the steps.")
            for y in (290, 308, 510):
                page.draw_line((100, y), (400, y))
            for index, row in enumerate(rows):
                for x, cell in zip((100, 200, 300), row, strict=True):
                    page.insert_text((x, 303 + 17 * index), cell)
            watermark(page)
            path = Path(folder) / "p.pdf"
            doc.save(path)
            detail = json.loads(server_reader.get_asset(str(path), "table:1")[0].text)
        self.assertIn("| s5 | 35 | 45 |", detail["content"])
        self.assertNotRegex(detail["content"], "Review|Only|For")


class HangingBracketTest(unittest.TestCase):
    def test_a_hanging_bracket_stays_in_its_place(self):
        # an extension font puts the origin of a bracket at its top, above the baseline of the row
        row = [glyph("a", 60), glyph("(", 66, 92, True), glyph("b", 72), glyph(")", 78, 92, True)]
        rows, complete = rebuild(row, 100.0, 10.0)
        self.assertEqual([linear(items) for items in rows], ["a(b)"])
        self.assertTrue(complete)

    def test_a_bracket_does_not_split_the_second_row(self):
        first = [glyph("a", 60), glyph("b", 66)]
        second = [glyph("c", 60, 124), glyph("(", 66, 115.5, True), glyph("d", 72, 124), glyph(")", 78, 115.5, True)]
        rows, _ = rebuild(first + second, 100.0, 10.0)
        self.assertEqual([linear(items) for items in rows], ["ab", "c(d)"])


class OutlineTest(unittest.TestCase):
    def outline(self, draw):
        with tempfile.TemporaryDirectory() as folder:
            doc = fitz.open()
            draw(doc.new_page())
            path = Path(folder) / "p.pdf"
            doc.save(path)
            pages = extract(path)
        for number, line in enumerate((line for page in pages for line in page.lines), 1):
            line.id = number
        metrics = measure(pages)
        return [c.text for c in indexes._headings(indexes._candidates(pages, metrics))]

    def prose(self, page, top):
        for index in range(5):
            page.insert_text((72, top + 14 * index), "Plain running text of the paper that fills most of this line.")

    def test_a_number_printed_apart_from_its_title_is_a_heading(self):
        def draw(page):
            for index, title in enumerate(("Introduction", "Methodology", "Results")):
                top = 80 + 130 * index
                page.insert_text((72, top), str(index + 1), fontname="hebo", fontsize=11)
                page.insert_text((92, top), title, fontname="hebo", fontsize=11)
                self.prose(page, top + 25)

        self.assertEqual(self.outline(draw), ["1 Introduction", "2 Methodology", "3 Results"])

    def test_numbered_references_are_no_headings(self):
        def draw(page):
            page.insert_text((72, 80), "1. Introduction", fontname="hebo", fontsize=12)
            self.prose(page, 100)
            page.insert_text((72, 200), "2. Methods", fontname="hebo", fontsize=12)
            self.prose(page, 220)
            page.insert_text((72, 320), "References", fontname="hebo", fontsize=12)
            for index, name in enumerate(("Pan, B.; Hirota, K.", "Tang, Y.; Li, Z.", "Ou, R.; Young, A.L.")):
                page.insert_text((72, 345 + 14 * index), f"{index + 1}. {name} A title of a paper", fontsize=9)

        self.assertEqual(self.outline(draw), ["1. Introduction", "2. Methods", "References"])


class ExtensionSlotTest(unittest.TestCase):
    def test_big_brackets_and_wide_accents_of_cmex(self):
        self.assertEqual([equations.TEX_EXTENSION[chr(slot)] for slot in (0x44, 0x65, 0x68, 0x69)], list("⟨˜[]"))


class FractionBarTest(unittest.TestCase):
    def row(self, base):
        """'n = [a/b]' with tall brackets hanging from the top of the row and a bar on its axis."""
        return [
            Glyph("n", 10, base - 9, 15, base, base, 10.0, True),
            Glyph("=", 20, base - 9, 26, base, base, 10.0, False),
            Glyph("⌊", 30, base - 14, 34, base - 4, base - 14, 10.0, False, True),
            Glyph("a", 38, base - 16, 43, base - 7, base - 7, 10.0, True),
            Glyph("b", 38, base - 2, 43, base + 7, base + 7, 10.0, True),
            Glyph("⌋", 40, base - 14, 48, base - 4, base - 14, 10.0, False, True),
        ]

    def test_rows_are_found_from_their_bars(self):
        bars = [(36.0, 46.0, 97.5), (36.0, 46.0, 124.5)]
        rows, complete = rebuild(self.row(100) + self.row(127), 113.0, 10.0, bars)  # the number stands between the rows
        self.assertEqual([equations.linear(row).replace(" ", "") for row in rows], ["n=⌊(a)/(b)⌋"] * 2)
        self.assertTrue(complete)

    def test_only_strokes_inside_the_equation_are_bars(self):
        drawings = [{"rect": rect} for rect in ((40, 50, 60, 50), (0, 50, 200, 50), (40, 52, 60, 58), (40, 90, 60, 90))]
        self.assertEqual(equations.fraction_bars(drawings, (30, 40, 100, 80)), [(40.0, 60.0, 50.0)])


class NumberColumnTest(unittest.TestCase):
    def test_a_number_of_the_other_column_owns_no_row(self):
        def line(text, x0, x1, y0, column):
            return SimpleNamespace(
                id=(x0, y0), text=text, x0=x0, x1=x1, y0=y0, y1=y0 + 10, size=10.0, column=column, bold=False
            )

        number, other = line("(1)", 260, 275, 100, 0), line("(2)", 520, 535, 80, 1)
        upper, own = line("a = b", 80, 160, 82, 0), line("+ c", 90, 160, 100, 0)
        prose = [line("plain words of the running text", 36, 250, y, 0) for y in (20, 32, 44, 140)]
        metrics = SimpleNamespace(body_size=10.0, line_height=10.0, smaller=lambda size: size < 9)
        block = displays.display_block(number, [own], [*prose, upper, own, number, other], [number, other], metrics)
        self.assertEqual(block[1], 82)


class WholeFigureTest(unittest.TestCase):
    def region(self, draw, chosen=None):
        with tempfile.TemporaryDirectory() as folder:
            doc = fitz.open()
            page = doc.new_page()
            for index in range(8):
                page.insert_text((72, 60 + 14 * index), "Plain running text of the paper that fills most of this line.")
            draw(page)
            path = Path(folder) / "p.pdf"
            doc.save(path)
            pages = extract(path)
            metrics = measure(pages)
            found = regions.page_geometry(doc[0], pages[0], False, metrics, (50.0, 800.0))
        line = next(line for line in pages[0].lines if line.text.startswith("Figure 1"))
        return regions.whole_figure(boxes.line_box(line), chosen, found, pages[0], metrics)

    def panels(self, page):
        for x in (80, 300):
            for y in (200, 300):
                page.draw_rect(fitz.Rect(x, y, x + 40, y + 20))
                page.draw_rect(fitz.Rect(x + 80, y, x + 120, y + 20))

    def test_all_panels_between_the_text_and_the_caption(self):
        def draw(page):
            self.panels(page)
            page.insert_text((72, 350), "Figure 1: Four small panels.")

        region = self.region(draw)
        self.assertIsNotNone(region)
        for value, expected in zip(region, (80, 200, 420, 320), strict=True):
            self.assertAlmostEqual(value, expected, delta=2)

    def test_captions_side_by_side_are_left_alone(self):
        def draw(page):
            self.panels(page)
            page.insert_text((72, 350), "Figure 1: Left.")
            page.insert_text((300, 350), "Figure 2: Right.")

        self.assertIsNone(self.region(draw))

    def test_a_figure_below_its_caption_is_left_alone(self):
        def draw(page):
            self.panels(page)
            page.insert_text((72, 350), "Figure 1: Above its figure.")

        self.assertIsNone(self.region(draw, chosen=(80.0, 400.0, 200.0, 500.0)))


class ItemTest(unittest.TestCase):
    def read(self, draw, item):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {"CREPE_SCRATCH_BASE": folder}):
            doc = fitz.open()
            draw(doc.new_page())
            path = Path(folder) / "p.pdf"
            doc.save(path)
            return json.loads(server_reader.get_asset(str(path), item)[0].text)

    def test_a_row_opening_with_an_operator_goes_on_with_the_equation_above(self):
        def draw(page):
            for index in range(12):
                page.insert_text((72, 80 + 14 * index), "Plain running text of the paper fills this line of the page.")
            page.insert_text((90, 280), "F = a + b")
            page.insert_text((500, 280), "(1)")
            page.insert_text((130, 303), "- c + d,")
            page.insert_text((90, 326), "G = e + f")
            page.insert_text((500, 326), "(2)")

        first, second = self.read(draw, "equation:1"), self.read(draw, "equation:2")
        self.assertIn("c + d", first["content"].replace("  ", " "))
        self.assertNotIn("c + d", second["content"].replace("  ", " "))

    def test_two_figures_with_the_same_number_are_both_listed(self):
        def draw(page):
            for index, title in enumerate(("Learning curve.", "Confusion matrix.")):
                top = 80 + 250 * index
                page.draw_rect((100, top, 400, top + 150), fill=(0.5, 0.5, 0.5))
                page.insert_text((100, top + 170), f"Fig. 3. {title}")

        self.assertIn("Learning", self.read(draw, "figure:3")["caption"])
        self.assertIn("Confusion", self.read(draw, "figure:3b")["caption"])


if __name__ == "__main__":
    unittest.main()
