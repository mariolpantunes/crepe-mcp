"""The served tools of documents, presentations, spreadsheets, diagrams and research."""

from __future__ import annotations

import asyncio
import shutil
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from fastmcp import Client
from fastmcp.exceptions import ToolError
from pdf_fixtures import IsolatedTestCase

from crepe_mcp.server_diagrams import mcp as diagrams
from crepe_mcp.server_documents import mcp as documents
from crepe_mcp.server_presentations import mcp as presentations
from crepe_mcp.server_research import mcp as research
from crepe_mcp.server_spreadsheets import mcp as spreadsheets

XML = (
    '<mxfile><diagram id="p" name="P"><mxGraphModel><root><mxCell id="0"/><mxCell id="1" parent="0"/>'
    "</root></mxGraphModel></diagram></mxfile>"
)


def call(server, tool: str, **args):
    async def run():
        async with Client(server) as client:
            return await client.call_tool(tool, args)

    return asyncio.run(run()).structured_content


def names(server) -> set[str]:
    return {t.name for t in asyncio.run(server.list_tools())}


class TestToolNames(unittest.TestCase):
    def test_served_names(self):
        self.assertEqual(names(documents), {"build", "compile", "documents"})
        self.assertEqual(names(presentations), {"build", "compile", "presentations"})
        self.assertEqual(names(spreadsheets), {"build", "spreadsheets"})
        self.assertEqual(names(diagrams), {"build", "compile", "diagrams"})
        self.assertEqual(names(research), {"search", "fetch"})


class TestPresentationFlow(IsolatedTestCase):
    def test_set_keeps_what_it_does_not_name(self):
        deck = call(presentations, "build", slides=[{"title": "Old", "content": "text"}])["presentation_id"]
        call(presentations, "build", presentation_id=deck, edits=[{"op": "set", "index": 0, "title": "New"}])
        shown = call(presentations, "presentations", presentation_id=deck, slides=[0])["content"][0]
        self.assertEqual((shown["title"], shown["content"]), ("New", "text"))
        with self.assertRaisesRegex(ToolError, "new slide needs title and content"):
            call(presentations, "build", presentation_id=deck, edits=[{"op": "set", "index": 5, "title": "New"}])

    def test_build_edit_show_delete(self):
        slides = [{"title": f"S{i}", "content": "- a"} for i in range(3)]
        made = call(presentations, "build", meta={"title": "T"}, slides=slides)
        deck = made["presentation_id"]
        self.assertEqual((made["applied"], len(made["slides"])), (3, 3))
        edits = [{"op": "delete", "index": 0}, {"op": "move", "index": 1, "to": 0}]
        self.assertEqual(len(call(presentations, "build", presentation_id=deck, edits=edits)["slides"]), 2)
        shown = call(presentations, "presentations", presentation_id=deck, slides=[0])
        self.assertEqual(shown["content"][0]["title"], "S2")
        self.assertEqual(call(presentations, "compile", presentation_id=deck), {"valid": True, "compiled": False})
        with self.assertRaises(ToolError):
            call(presentations, "presentations", presentation_id=deck, action="delete")
        call(presentations, "presentations", presentation_id=deck, action="delete", confirm=True)
        with self.assertRaises(ToolError):
            call(presentations, "presentations", presentation_id=deck)

    def test_bad_edit_changes_nothing(self):
        deck = call(presentations, "build", meta={"title": "T"})["presentation_id"]
        with self.assertRaises(ToolError):
            call(presentations, "build", presentation_id=deck, edits=[{"op": "set", "index": 0}])
        self.assertEqual(call(presentations, "presentations", presentation_id=deck)["slides"], [])


class TestDocumentFlow(IsolatedTestCase):
    def test_edits_keep_what_they_do_not_name(self):
        edits = [
            {"chapter": 0, "title": "One", "content": "Intro."},
            {"chapter": 0, "section": 0, "title": "Part", "content": "Text.", "level": 3},
            {"chapter": 0, "title": "First"},
            {"chapter": 0, "section": 0, "content": "New text."},
        ]
        report = call(documents, "build", edits=edits)["document_id"]
        source = call(documents, "documents", document_id=report, action="export")["markdown"]
        for expected in ("# First\n\nIntro.", "### Part\n\nNew text."):
            self.assertIn(expected, source)
        for wrong, message in (
            ({"chapter": 1, "content": "x"}, "new chapter needs a title"),
            ({"chapter": 0, "section": 1, "title": "x"}, "new section needs title and content"),
        ):
            with self.subTest(message), self.assertRaisesRegex(ToolError, message):
                call(documents, "build", document_id=report, edits=[wrong])

    def test_build_and_export(self):
        edits = [{"chapter": 0, "title": "Intro"}, {"chapter": 0, "section": 0, "title": "Aim", "content": "text"}]
        made = call(documents, "build", meta={"title": "Report"}, edits=edits)
        self.assertEqual(made["applied"], 2)
        target = self.tmp_path / "r.md"
        call(documents, "documents", document_id=made["document_id"], action="export", output_path=str(target))
        self.assertIn("Aim", target.read_text())


class TestSpreadsheetFlow(IsolatedTestCase):
    def test_create_edit_list(self):
        path = str(self.tmp_path / "a.xlsx")
        call(spreadsheets, "build", path=path, sheets=[{"name": "S", "headers": ["a"], "rows": [[1]]}])
        with self.assertRaises(ToolError):
            call(spreadsheets, "build", path=path, sheets=[{"name": "S"}])
        call(spreadsheets, "build", path=path, edits=[{"sheet": "S", "cells": {"B2": "=A2*2"}}])
        self.assertIn("=A2*2", str(call(spreadsheets, "spreadsheets", path=path)))
        self.assertEqual(call(spreadsheets, "spreadsheets", path=str(self.tmp_path))["workbooks"], ["a.xlsx"])


class TestDiagramFlow(IsolatedTestCase):
    def test_create_edit_inspect(self):
        path = str(self.tmp_path / "d.drawio")
        call(diagrams, "build", path=path, xml=XML)
        cells = [
            {"id": "a", "value": "A", "x": 0, "y": 0},
            {"id": "b", "value": "B", "x": 200, "y": 0},
            {"id": "e", "source": "a", "target": "b"},
        ]
        call(diagrams, "build", path=path, cells=cells)
        self.assertEqual([c["id"] for c in call(diagrams, "diagrams", path=path)["cells"]], ["a", "b", "e"])
        call(diagrams, "build", path=path, cells=[{"id": "a", "delete": True}])
        self.assertEqual([c["id"] for c in call(diagrams, "diagrams", path=path)["cells"]], ["b"])

    def test_bad_xml_is_not_written(self):
        path = self.tmp_path / "d.drawio"
        for xml in ("<mxfile>", '<!DOCTYPE x [<!ENTITY a "b">]><mxfile/>'):
            with self.assertRaises(ToolError):
                call(diagrams, "build", path=str(path), xml=xml)
        self.assertFalse(path.exists())
        self.assertEqual(list(self.tmp_path.glob("*.drawio")), [])

    @unittest.skipUnless(shutil.which("drawio"), "drawio is not installed")
    def test_compile(self):
        path = str(self.tmp_path / "d.drawio")
        call(diagrams, "build", path=path, xml=XML)
        call(diagrams, "build", path=path, cells=[{"id": "a", "value": "A", "x": 0, "y": 0}])
        out = self.tmp_path / "d.png"
        call(diagrams, "compile", path=path, output_path=str(out))
        self.assertTrue(Path(out).is_file())


class TestResearchFlow(unittest.TestCase):
    def test_sources_are_merged_and_failures_reported(self):
        paper = {"title": "Opposition DE", "doi": "10.1/x"}
        with (
            patch("crepe_mcp.server_research.academic_search", return_value={"papers": [{"title": "Opposition-DE"}]}),
            patch("crepe_mcp.server_research.openalex_search", return_value={"papers": [paper]}),
            patch("crepe_mcp.server_research.arxiv_search", return_value={"papers": [], "error": "HTTP 500"}),
        ):
            reply = call(research, "search", queries=["de"])
        self.assertEqual(reply["found"], 1)
        self.assertEqual(reply["results"][0]["doi"], "10.1/x")
        self.assertEqual(reply["results"][0]["source"], "scholar+openalex")
        self.assertIn("HTTP 500", reply["problems"][0])

    def test_a_slow_source_does_not_hold_back_the_others(self):
        release = threading.Event()
        self.addCleanup(release.set)
        with (
            patch("crepe_mcp.server_research.SEARCH_SECONDS", 0.3),
            patch(
                "crepe_mcp.server_research.academic_search", side_effect=lambda *_: release.wait(5) and {"papers": []}
            ),
            patch("crepe_mcp.server_research.openalex_search", return_value={"papers": [{"title": "Found"}]}),
        ):
            reply = call(research, "search", queries=["a", "b"], sources=["scholar", "openalex"])
        self.assertEqual([r["title"] for r in reply["results"]], ["Found"])
        self.assertIn("scholar: no answer in", reply["problems"][0])

    def test_a_source_at_its_budget_is_asked_once(self):
        spent = {"papers": [], "error": "OpenAlex daily budget or rate limit reached (HTTP 429)."}
        with (
            patch("crepe_mcp.server_research.openalex_search", return_value=spent) as ask,
            patch("crepe_mcp.server_research.arxiv_search", return_value={"papers": [{"title": "Found"}]}),
        ):
            reply = call(research, "search", queries=["a", "b", "c"], sources=["openalex", "arxiv"])
        self.assertEqual(ask.call_count, 1)
        self.assertEqual(len(reply["problems"]), 1)

    def test_fetch_reads_several_targets(self):
        with patch("crepe_mcp.server_research.wikipedia_read", return_value={"content": "x"}):
            reply = call(research, "fetch", targets=["wikipedia:A", "wikipedia:B"])
        self.assertEqual([p["target"] for p in reply["pages"]], ["wikipedia:A", "wikipedia:B"])


if __name__ == "__main__":
    unittest.main()
