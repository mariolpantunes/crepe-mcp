"""The served reader tools: load, read with several targets, unload."""

from __future__ import annotations

import asyncio
import unittest

from fastmcp import Client
from fastmcp.exceptions import ToolError
from pdf_fixtures import IsolatedTestCase, build_fixture

from crepe_mcp.reader.store import close_all
from crepe_mcp.server_reader import mcp


def call(tool: str, **args):
    async def run():
        async with Client(mcp) as client:
            return await client.call_tool(tool, args)

    return asyncio.run(run())


def texts(result) -> str:
    return "\n".join(block.text for block in result.content if block.type == "text")


class TestReaderFlow(IsolatedTestCase):
    def setUp(self):
        super().setUp()
        self.addCleanup(close_all)
        self.pdf = str(build_fixture("ieee_single", self.tmp_path))

    def test_three_tools(self):
        self.assertEqual({t.name for t in asyncio.run(mcp.list_tools())}, {"load", "read", "unload"})

    def test_load_lists_item_ids(self):
        reply = call("load", path=self.pdf).data
        self.assertGreater(reply["pages"], 1)
        self.assertIn("equation", reply["items"])

    def test_several_targets_in_one_reply(self):
        reply = call("read", path=self.pdf, pages="1", items=["equation:1", "reference"], queries=["the"])
        text = texts(reply)
        for header in ("### pages 1", "### equation:1", "### reference list", "### search the"):
            self.assertIn(header, text)
        self.assertIn("image", [block.type for block in reply.content])

    def test_page_list(self):
        text = texts(call("read", path=self.pdf, pages="1, 3-4"))
        self.assertIn("### pages 1", text)
        self.assertIn("### pages 3-4", text)

    def test_a_bad_target_does_not_lose_the_others(self):
        text = texts(call("read", path=self.pdf, items=["equation:1", "table:99"]))
        self.assertIn("### equation:1", text)
        self.assertIn("ERROR table:99", text)

    def test_only_bad_targets_fail(self):
        with self.assertRaises(ToolError):
            call("read", path=self.pdf, items=["table:99"])

    def test_page_image_and_save(self):
        self.assertIn("image", [b.type for b in call("read", path=self.pdf, images=["page:1"]).content])
        target = self.tmp_path / "out.png"
        call("read", path=self.pdf, images=["page:1"], save_to=str(target))
        self.assertTrue(target.is_file())
        markdown = self.tmp_path / "out.md"
        call("read", path=self.pdf, save_to=str(markdown))
        self.assertTrue(markdown.is_file())

    def test_save_also_answers_the_other_targets(self):
        markdown = self.tmp_path / "all.md"
        text = texts(call("read", path=self.pdf, queries=["the"], images=["page:1"], save_to=str(markdown)))
        self.assertTrue(markdown.is_file())
        for expected in (str(markdown), "### search the", "### image page:1"):
            self.assertIn(expected, text)

    def test_a_saved_file_is_reported_when_the_other_targets_fail(self):
        text = texts(call("read", path=self.pdf, items=["table:99"], save_to=str(self.tmp_path / "one.md")))
        self.assertIn("one.md", text)
        self.assertIn("ERROR table:99", text)

    def test_unload_deletes_the_store_and_the_memory(self):
        first = texts(call("read", path=self.pdf, pages="1"))
        self.assertIn("Same result", texts(call("read", path=self.pdf, pages="1")))
        self.assertTrue(list(self.tmp_path.rglob("paper.sqlite")))
        call("unload", path=self.pdf)
        self.assertFalse(list(self.tmp_path.rglob("paper.sqlite")))
        self.assertEqual(texts(call("read", path=self.pdf, pages="1")), first)


if __name__ == "__main__":
    unittest.main()
