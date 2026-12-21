"""Broken ToUnicode maps are repaired, symbols drawn as shapes are detected, and repeated calls are stopped."""

from __future__ import annotations

import json
import unittest
from unittest import mock

import pymupdf as fitz
from fastmcp.exceptions import ToolError
from pdf_fixtures import IsolatedTestCase, PaperBuilder, build_fixture, filler
from test_reader_server import call, data

from crepe_mcp.reader import repeat
from crepe_mcp.reader.assets import _drawn_glyphs
from crepe_mcp.reader.store import close_all
from crepe_mcp.reader.unicode_repair import open_pdf, repair, repair_cmap
from crepe_mcp.server_reader import _equation_reply

TEXT = "KAN"


def broken_pdf(target: str = "D835") -> bytes:
    """A page whose font maps every glyph of TEXT to `target`, as a faulty producer does."""
    font = fitz.Font("tiro")
    with fitz.open() as doc:
        page = doc.new_page()
        writer = fitz.TextWriter(page.rect)
        writer.append((72, 72), TEXT, font=font, fontsize=12)
        writer.write_text(page)
        xref = doc.get_page_fonts(0)[0][0]
        stream = int(doc.xref_get_key(xref, "ToUnicode")[1].split()[0])
        entries = "".join(f"<{font.has_glyph(ord(c)):04X}> <{target}>\n" for c in TEXT)
        cmap = (
            "/CIDInit /ProcSet findresource begin 12 dict begin begincmap\n"
            "1 begincodespacerange <0000> <FFFF> endcodespacerange\n"
            f"{len(TEXT)} beginbfchar\n{entries}endbfchar\n"
            "endcmap CMapName currentdict /CMap defineresource pop end end\n"
        )
        doc.update_stream(stream, cmap.encode())
        return doc.tobytes()


class TestRepair(unittest.TestCase):
    def test_half_surrogate_and_null_targets_are_rebuilt_from_the_font(self):
        for target in ("D835", "DC3E", "0000"):
            with self.subTest(target=target):
                pdf = broken_pdf(target)
                with fitz.open("pdf", pdf) as doc:
                    self.assertNotIn(TEXT, doc[0].get_text())
                with fitz.open("pdf", pdf) as doc:  # repair comes before any text: MuPDF keeps a loaded font
                    self.assertEqual(repair(doc), len(TEXT))
                    self.assertIn(TEXT, doc[0].get_text())

    def test_healthy_document_is_untouched(self):
        with fitz.open() as doc:
            doc.new_page().insert_text((72, 72), TEXT)
            self.assertEqual(repair(doc), 0)

    def test_supplementary_characters_are_written_as_pairs(self):
        cmap = "1 beginbfchar\n<0007> <D835>\n<0008> <D835DC3E>\nendbfchar\n"
        repaired, fixed = repair_cmap(cmap, {7: 0x1D43E, 8: 0x41})
        self.assertEqual(fixed, 1)
        self.assertIn("<0007> <D835DC3E>", repaired)
        self.assertIn("<0008> <D835DC3E>", repaired)  # a whole pair is not an error

    def test_broken_range_becomes_single_entries(self):
        cmap = "1 beginbfrange\n<0010> <0011> <D835>\nendbfrange\nendcmap\n"
        repaired, fixed = repair_cmap(cmap, {16: 0x1D43E, 17: 0x1D434})
        self.assertEqual(fixed, 2)
        self.assertIn("<0010> <D835DC3E>", repaired)
        self.assertIn("<0011> <D835DC34>", repaired)

    def test_unknown_glyph_is_left(self):
        cmap = "1 beginbfchar\n<0009> <D835>\nendbfchar\n"
        self.assertEqual(repair_cmap(cmap, {}), (cmap, 0))


class TestOpenPdf(IsolatedTestCase):
    def test_file_is_not_changed(self):
        path = self.tmp_path / "broken.pdf"
        path.write_bytes(broken_pdf())
        before = path.read_bytes()
        with open_pdf(path) as doc:
            self.assertIn(TEXT, doc[0].get_text())
        self.assertEqual(path.read_bytes(), before)


class TestDrawnSymbols(unittest.TestCase):
    BLOCK = (0.0, 0.0, 200.0, 40.0)

    def drawings(self, draw):
        with fitz.open() as doc:
            page = doc.new_page()
            shape = page.new_shape()
            draw(shape)
            shape.finish(fill=(0, 0, 0))
            shape.commit()
            return page.get_drawings()

    def test_curved_tall_shape_is_a_symbol(self):
        found = self.drawings(lambda s: s.draw_bezier((10, 10), (6, 13), (6, 16), (10, 19)))
        self.assertTrue(_drawn_glyphs(found, self.BLOCK, 12.0))

    def test_fraction_bar_is_not(self):
        found = self.drawings(lambda s: s.draw_rect(fitz.Rect(10, 20, 60, 20.5)))
        self.assertFalse(_drawn_glyphs(found, self.BLOCK, 12.0))


class TestUnreadableEquation(IsolatedTestCase):
    def build(self, brackets: bool) -> str:
        builder = PaperBuilder()
        builder.new_page()
        builder.paragraph(filler(1, 4))
        builder.paragraph("The loss is defined as follows.")
        top = builder.y
        builder.equation([("y", "italic"), ("=", "normal"), ("x", "italic")], 1)
        if brackets:
            shape = builder.page.new_shape()
            left = builder.column_box()[0] + 70
            shape.draw_bezier((left, top + 8), (left - 4, top + 11), (left - 4, top + 14), (left, top + 17))
            shape.finish(fill=(0, 0, 0))
            shape.commit()
        builder.paragraph(f"where x is the input, as Eq. (1) shows. {filler(2, 4)}")
        self.addCleanup(close_all)
        return str(builder.save(self.tmp_path / f"eq{int(brackets)}.pdf"))

    def test_equation_comes_as_text_and_image_without_asking(self):
        for brackets, note in ((False, "check it against the image"), (True, "drawn as shapes")):
            with self.subTest(brackets=brackets):
                reply = call("get_asset", path=self.build(brackets), asset="equation:1").content
                detail = json.loads(reply[0].text)
                self.assertEqual(detail["format"], "text")
                self.assertIn("y = x", detail["content"])
                self.assertNotIn("<math", detail["content"])
                self.assertIn(note, detail["note"])
                self.assertEqual(reply[1].type, "image")


class TestUnreadableReply(unittest.TestCase):
    def test_no_text_gives_a_warning(self):
        for content, stored in (("y = \ufffd", "unreadable"), ("", "text"), ("\ufffd\n<math></math>", "text+mathml")):
            with self.subTest(content=content):
                detail = {"content": content, "format": stored}
                _equation_reply(detail, 3)
                self.assertEqual(detail["content"], "")
                self.assertIn("render page 3", detail["warning"])

    def test_readable_text_has_no_warning(self):
        detail = {"content": "y = x\n<math></math>", "format": "text+mathml"}
        _equation_reply(detail, 3)
        self.assertEqual(detail["content"], "y = x")
        self.assertNotIn("warning", detail)


class TestRepeatGuard(IsolatedTestCase):
    def setUp(self):
        super().setUp()
        self.addCleanup(close_all)
        self.pdf = str(build_fixture("ieee_single", self.tmp_path))

    def test_notice_then_error_then_again(self):
        first = data("search_document", path=self.pdf, query="the")
        self.assertIn("total_hits", first)
        second = data("search_document", path=self.pdf, query="the", max_hits=15)
        self.assertIn("Same result", second["repeated"])
        with self.assertRaisesRegex(ToolError, "Repeated 3 times"):
            call("search_document", path=self.pdf, query="the")
        self.assertEqual(
            data("search_document", path=self.pdf, query="the", again=True)["total_hits"], first["total_hits"]
        )

    def test_text_and_item_tools_are_guarded(self):
        data("read_pages", path=self.pdf, first_page=1, last_page=1)
        self.assertIn("Same result", data("read_pages", path=self.pdf, first_page=1, last_page=1))
        item = data("list_assets", path=self.pdf)["items"][0]["id"]
        call("get_asset", path=self.pdf, asset=item)
        self.assertIn("Same result", call("get_asset", path=self.pdf, asset=item).content[0].text)

    def test_idle_entries_expire(self):
        self.assertIsNone(repeat.check("t", "doc", "reply"))
        with mock.patch.object(repeat.time, "monotonic", return_value=1e12):
            self.assertIsNone(repeat.check("t", "doc", "reply"))


if __name__ == "__main__":
    unittest.main()
