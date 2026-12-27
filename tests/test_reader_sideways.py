"""A landscape table set sideways on a portrait page is read, not dropped as rotated text."""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pymupdf as fitz

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from crepe_mcp import server_reader  # noqa: E402
from crepe_mcp.reader import crops  # noqa: E402
from crepe_mcp.reader.document import extract  # noqa: E402


class SidewaysPageTest(unittest.TestCase):
    def pages(self, turned_rows: int) -> str:
        with tempfile.TemporaryDirectory() as folder:
            doc = fitz.open()
            page = doc.new_page()
            page.insert_text((72, 72), "Upright running text of the page.")
            for row in range(turned_rows):
                page.insert_text((150 + 20 * row, 700), f"[{row + 1}] sideways survey row number {row + 1}", rotate=90)
            path = Path(folder) / "p.pdf"
            doc.save(path)
            return extract(path)[0].text

    def test_sideways_page_reads_the_turned_text_in_order(self):
        text = self.pages(12)
        self.assertIn("[1] sideways survey row number 1", text)
        self.assertLess(text.index("[2] sideways"), text.index("[12] sideways"))
        self.assertNotIn("Upright running text", text)

    def test_a_sideways_table_is_located_with_its_cells(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {"CREPE_SCRATCH_BASE": folder}):
            doc = fitz.open()
            page = doc.new_page()
            page.insert_text((100, 700), "Table 1. A sideways comparison.", rotate=90)
            for row in range(12):
                page.insert_text((150 + 20 * row, 700), f"[{row + 1}] sideways survey row number {row + 1}", rotate=90)
            path = Path(folder) / "p.pdf"
            doc.save(path)
            reply = server_reader.get_asset(str(path), "table:1")
        detail = json.loads(reply[0].text)
        self.assertIn("sideways page", detail["located_by"])
        self.assertIn("survey row number 12", detail["content"])

    def test_two_columns_of_proof_line_numbers_are_dropped(self):
        with tempfile.TemporaryDirectory() as folder:
            doc = fitz.open()
            page = doc.new_page()
            for row in range(20):
                page.insert_text((20, 80 + 30 * row), str(row + 1))
                page.insert_text((60, 90 + 30 * row), str(146 + row))
                page.insert_text((120, 85 + 30 * row), f"Running text line {chr(97 + row)} of the manuscript.")
            path = Path(folder) / "p.pdf"
            doc.save(path)
            text = extract(path)[0].text
        self.assertNotRegex(text, r"(?m)^\d+$")
        self.assertIn("Running text line a", text)

    def test_a_page_image_is_trimmed_to_its_content(self):
        with tempfile.TemporaryDirectory() as folder:
            doc = fitz.open()
            page = doc.new_page(width=600, height=800)
            page.insert_text((200, 300), "Small block of text")
            path = Path(folder) / "p.pdf"
            doc.save(path)
            png = fitz.Pixmap(crops.page_png(path, 1, [(200, 290, 300, 303)], 1000))
        self.assertLess(png.height, png.width)

    def test_a_short_turned_label_stays_out(self):
        doc_text = self.pages(0)
        self.assertIn("Upright running text", doc_text)
        self.assertNotIn("sideways", doc_text)


if __name__ == "__main__":
    unittest.main()
