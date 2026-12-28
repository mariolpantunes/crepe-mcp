"""tests/test_perf.py — indexed lookups, checks over many pieces and page images keep the order of their input.

Run with: python -m unittest discover -s tests -p "test_perf.py" -v
"""

import random
import tempfile
import unittest
from pathlib import Path

import pymupdf

from crepe_mcp import doc_store, exporter, linter, store
from crepe_mcp.reader.document import Line
from crepe_mcp.reader.indexes import _centre, _RowIndex


def make_line(i: int, column: int, y0: float, height: float) -> Line:
    return Line(
        id=i,
        page=1,
        seq=i,
        region="body",
        column=column,
        x0=0.0,
        y0=y0,
        x1=10.0,
        y1=y0 + height,
        text="x",
        font="f",
        size=10.0,
        bold=False,
        italic=False,
        mono=False,
        color=0,
    )


class TestRowIndex(unittest.TestCase):
    def test_matches_the_scan_it_replaces(self):
        rng = random.Random(7)
        lines = [
            make_line(i, rng.randint(0, 2), round(rng.uniform(0, 400), 1), rng.choice([8.0, 10.0, 12.0]))
            for i in range(300)
        ]
        index = _RowIndex(lines)
        for tolerance in (0.0, 2.5, 5.0, 17.0):
            for line in lines:
                expected = {
                    other.id
                    for other in lines
                    if other.id != line.id
                    and other.column == line.column
                    and abs(_centre(other) - _centre(line)) <= tolerance
                }
                self.assertEqual({m.id for m in index.mates(line, tolerance)}, expected)

    def test_boundary_values_are_inclusive_like_the_scan(self):
        a, b = make_line(1, 0, 0.0, 10.0), make_line(2, 0, 3.0, 10.0)  # centres 5.0 and 8.0
        self.assertEqual([m.id for m in _RowIndex([a, b]).mates(a, 3.0)], [2])
        self.assertEqual(_RowIndex([a, b]).mates(a, 2.999), [])


class TestLintOrder(unittest.TestCase):
    BODIES = [
        "ok slide",
        "\\begin{center}x\\end{center}",
        "![](/nope/missing.png)",
        "fine",
        "\\textbf{bold} and ![](/also/missing.png)",
        "",
        "last",
    ]

    def test_presentation_issues_keep_slide_order(self):
        pres = store.new_presentation(title="T")
        for i, body in enumerate(self.BODIES):
            store.upsert_slide(pres, i, "" if i == 3 else f"S{i}", body)
        report = linter.lint_presentation_content(pres)
        expected = []
        for i, body in enumerate(self.BODIES):
            if i == 3:
                expected.append(("missing_title", i))
            expected += [
                (x.type, x.slide_index) for x in linter._check_markdown(body, workdir=pres.workdir, slide_index=i)
            ]
        self.assertEqual([(x.type, x.slide_index) for x in report.issues], expected)
        self.assertGreaterEqual(len(expected), 4)
        store.delete_presentation(pres.id)

    def test_document_issues_keep_chapter_and_section_order(self):
        doc = doc_store.new_document(title="D")
        doc_store.set_chapter(doc, 0, "One", "\\begin{center}intro\\end{center}")
        for si, body in enumerate(self.BODIES[:4]):
            doc_store.set_section(doc, 0, si, "" if si == 3 else f"S{si}", body)
        doc_store.set_chapter(doc, 1, "Two", "")
        doc_store.set_section(doc, 1, 0, "A", self.BODIES[4])
        report = linter.lint_document_content(doc)
        key = [(x.type, x.chapter_index, x.section_index, x.line) for x in report.issues]
        self.assertEqual(key, sorted(key, key=lambda place: (place[1], -1 if place[2] is None else place[2])))
        self.assertGreaterEqual(len(key), 5)
        doc_store.delete_document(doc.id)


class TestRender(unittest.TestCase):
    def test_one_png_per_page_in_order(self):
        with tempfile.TemporaryDirectory() as tmp:
            pdf = Path(tmp) / "slides.pdf"
            with pymupdf.open() as doc:
                for width in range(300, 700, 100):
                    doc.new_page(width=width, height=200)
                doc.save(pdf)
            names = exporter.render_pdf_to_pngs(str(pdf), str(Path(tmp) / "out"), dpi=72)
            self.assertEqual([Path(name).name for name in names], [f"slide_{n:03d}.png" for n in range(1, 5)])
            self.assertEqual([pymupdf.Pixmap(name).width for name in names], [300, 400, 500, 600])


if __name__ == "__main__":
    unittest.main()
