"""Layouts of submitted manuscripts: lists numbered '1.', glued equation numbers, tables in parts, plots on white."""

import json
import unittest

import pymupdf as fitz
from pdf_fixtures import IsolatedTestCase

from crepe_mcp.reader.store import DocumentStore, close_all

PROSE = "Plain running text of the paper that fills most of this line."


class LayoutTest(IsolatedTestCase):
    def setUp(self):
        super().setUp()
        self.addCleanup(close_all)

    def store(self, draw, pages=1):
        doc = fitz.open()
        for _ in range(pages):
            doc.new_page()
        draw(*(doc[number] for number in range(pages)))
        path = self.tmp_path / "p.pdf"
        doc.save(path)
        return DocumentStore.open(path)

    def items(self, store, kind):
        return {item["id"]: item for item in store.assets(None) if item["kind"] == kind}

    def prose(self, page, top, lines=6, x=72, text=PROSE):
        for index in range(lines):
            page.insert_text((x, top + 14 * index), text)

    def box(self, item):
        return [item[key] for key in ("x0", "y0", "x1", "y1")]

    def test_references_numbered_with_a_dot(self):
        def draw(page):
            self.prose(page, 80)
            page.insert_text((72, 200), "References", fontname="hebo", fontsize=12)
            for index, name in enumerate(("Pan, B.", "Tang, Y.", "Ou, R.")):
                page.insert_text((72, 225 + 28 * index), f"{index + 1}. {name} A title of a paper on this subject.")
                page.insert_text((86, 239 + 28 * index), "2019. In the volume of a journal, pages 1 to 9.")

        found = self.items(self.store(draw), "reference")
        self.assertEqual([item["number"] for item in found.values()], ["1", "2", "3"])

    def test_a_panel_letter_after_the_caption_is_not_part_of_the_number(self):
        def draw(page):
            self.prose(page, 60)
            page.draw_rect((100, 200, 400, 350), fill=(0.5, 0.5, 0.5))
            page.insert_text((100, 370), "FIGURE 5. (a) Power of the device. (b) Its speed.")

        self.assertEqual(list(self.items(self.store(draw), "figure")), ["figure:5"])

    def test_a_word_that_starts_like_a_caption_is_text(self):
        def draw(page):
            self.prose(page, 60)
            page.insert_text((72, 200), "Algorithmic")

            page.insert_text((72, 214), "I. The transparency of a model is a term of the field.")

        self.assertEqual(self.items(self.store(draw), "algorithm"), {})

    def test_an_equation_number_glued_to_its_formula(self):
        def draw(page):
            self.prose(page, 60)
            page.insert_text((120, 180), "x = a + b" + " " * 125 + "(8)")
            self.prose(page, 220)

        self.assertEqual(list(self.items(self.store(draw), "equation")), ["equation:8"])

    def test_equation_numbers_of_an_appendix(self):
        def draw(page):
            self.prose(page, 60, lines=10)
            for index, number in enumerate(("(3.2)", "(A1)")):
                page.insert_text((120, 230 + 40 * index), "x = a + b")
                page.insert_text((480, 230 + 40 * index), number)

        numbers = {item["number"].replace(".", "") for item in self.items(self.store(draw), "equation").values()}
        self.assertEqual(numbers, {"32", "A1"})

    def test_a_table_printed_in_parts(self):
        def draw(page):
            self.prose(page, 60)
            page.insert_text((72, 170), "Table 2. Criteria of the search")
            for index, title in enumerate(("(a) Included", "(b) Excluded")):
                top = 186 + 70 * index
                page.insert_text((72, top), title)
                for y in (top + 8, top + 48):
                    page.draw_line((72, y), (450, y))
                for row in range(2):
                    page.insert_text((76, top + 22 + 14 * row), f"ID{row}")
                    page.insert_text((200, top + 22 + 14 * row), f"Rule {row} of part {title[:3]}")
            self.prose(page, 360)

        table = self.items(self.store(draw), "table")["table:2"]
        self.assertIn("part (a)", table["content"])
        self.assertIn("part (b)", table["content"])
        self.assertLess(table["y1"], 345)

    def test_a_drawing_above_the_next_caption_belongs_to_it(self):
        def draw(page):
            self.prose(page, 50, lines=3)
            page.draw_rect((72, 100, 500, 300), color=None, fill=(1, 1, 1))
            for index in range(6):
                page.draw_line((90, 120 + 25 * index), (480, 122 + 25 * index))
            page.insert_text((72, 312), "Figure 1. Schedule of the tasks.")
            page.draw_rect((100, 330, 400, 480), fill=(0.5, 0.5, 0.5))
            page.insert_text((72, 496), "Figure 2. Positions of the units.")
            self.prose(page, 530)

        figures = self.items(self.store(draw), "figure")
        self.assertLessEqual(self.box(figures["figure:1"])[3], 315)
        self.assertGreaterEqual(self.box(figures["figure:2"])[1], 312)

    def test_centred_section_numbers_apart_from_their_titles(self):
        def draw(page):
            for index, (number, title) in enumerate((("I.", "INTRODUCTION"), ("II.", "PROPOSED SYSTEM"))):
                top, width = 80 + 150 * index, fitz.get_text_length(title, "hebo", 11)
                page.insert_text((197 - width / 2, top), number, fontname="hebo", fontsize=11)
                page.insert_text((217 - width / 2, top), title, fontname="hebo", fontsize=11)
                self.prose(page, top + 25)

        titles = [section["title"] for section in self.store(draw).outline()]
        self.assertEqual(titles, ["INTRODUCTION", "PROPOSED SYSTEM"])

    def test_a_title_page_without_an_abstract_heading(self):
        def draw(cover, title, *rest):
            cover.insert_text((72, 80), "Manuscript ID: X-2026-0001")
            cover.insert_text((72, 100), "Manuscript Type: Survey")
            title.insert_text((72, 80), "A survey of things", fontname="hebo", fontsize=16)
            self.prose(title, 120)
            title.insert_text((72, 230), "Additional Key Words and Phrases: things, surveys")
            for page in rest:
                page.insert_text((72, 80), "1 Introduction", fontname="hebo", fontsize=12)
                self.prose(page, 110)

        manuscript = self.store(draw, pages=3).manuscript_pages()
        self.assertEqual((manuscript["first"], manuscript["last"]), (2, 3), json.dumps(manuscript))


if __name__ == "__main__":
    unittest.main()
