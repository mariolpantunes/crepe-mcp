"""tests/test_compiler.py — the pandoc commands of decks and documents, and what a failed build says.

pandoc is stubbed, so these tests also run where it is not installed.

Run with: python -m unittest discover -s tests -p "test_compiler.py" -v
"""

import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from crepe_mcp import compiler, doc_store, store
from crepe_mcp.compiler import CompileError


class CompilerTestCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.commands: list[list[str]] = []
        self.missing: set[str] = set()
        self.returncode, self.writes = 0, True
        for name, fake in (("subprocess.run", self.pandoc), ("shutil.which", self.which)):
            patcher = mock.patch(f"crepe_mcp.compiler.{name}", fake)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.deck = store.new_presentation(title="Deck")
        self.addCleanup(store.delete_presentation, self.deck.id)
        self.report = doc_store.new_document(title="Report")
        self.addCleanup(doc_store.delete_document, self.report.id)

    def which(self, name):
        return None if name in self.missing else f"/usr/bin/{name}"

    def pandoc(self, command, **_):
        self.commands.append(command)
        if self.writes:
            Path(command[command.index("-o") + 1]).write_bytes(b"x")
        return subprocess.CompletedProcess(command, self.returncode, "", "bad input\n")


class TestCommands(CompilerTestCase):
    def test_deck_pdf_gets_a_table_of_contents_only_with_sections(self):
        store.append_slide(self.deck, "One", "text")
        compiler.compile_to_pdf(self.deck, str(self.folder / "new" / "a.pdf"))
        store.append_slide(self.deck, "", "# Part")
        compiler.compile_to_pdf(self.deck, str(self.folder / "b.pdf"))
        self.assertIn("--pdf-engine=lualatex", self.commands[0])
        self.assertEqual(["--toc" in command for command in self.commands], [False, True])

    def test_reference_doc_is_passed_for_office_formats(self):
        template = self.folder / "template.pptx"
        template.write_bytes(b"x")
        compiler.compile_to_pptx(self.deck, str(self.folder / "a.pptx"), reference_doc=str(template))
        compiler.compile_document_to_docx(self.report, str(self.folder / "a.docx"), reference_doc=str(template))
        for command in self.commands:
            self.assertIn(f"--reference-doc={template}", command)

    def test_document_options_follow_its_metadata(self):
        doc_store.update_document_metadata(self.report, toc=False, number_sections=True)
        compiler.compile_document_to_pdf(self.report, str(self.folder / "a.pdf"))
        self.assertNotIn("--toc", self.commands[0])
        self.assertIn("--number-sections", self.commands[0])


class TestFailures(CompilerTestCase):
    def fails(self, message, name="a.pdf", **options):
        build = compiler.compile_document_to_pdf if name.endswith(".pdf") else compiler.compile_document_to_docx
        with self.assertRaisesRegex(CompileError, message):
            build(self.report, str(self.folder / name), **options)

    def test_missing_programs_and_templates_are_named(self):
        self.fails("reference_doc not found", "a.docx", reference_doc="/no/such.docx")
        self.missing = {"lualatex"}
        self.fails("lualatex is not installed")
        self.missing = {"pandoc"}
        self.fails("pandoc is not installed")
        self.assertEqual(self.commands, [])

    def test_pandoc_problems_are_reported(self):
        self.returncode = 1
        self.fails("failed building PDF:\nbad input")
        self.fails("failed building DOCX", "a.docx")
        self.returncode, self.writes = 0, False
        self.fails("not created", "b.docx")
        with mock.patch("crepe_mcp.compiler.subprocess.run", side_effect=subprocess.TimeoutExpired("pandoc", 120)):
            self.fails("timed out after 120s")


if __name__ == "__main__":
    unittest.main()
