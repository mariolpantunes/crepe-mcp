"""Tests for closing the idle Chromium browser in fetch_webpage (issue #3, no real browser)."""

import asyncio
import os
import unittest
from unittest import mock

from crepe_mcp import research


class FakePage:
    def __init__(self, gate: asyncio.Event | None):
        self.gate = gate

    async def goto(self, *_args, **_kwargs):
        if self.gate is not None:
            await self.gate.wait()

    async def inner_text(self, *_args, **_kwargs):
        return "page text"


class FakeContext:
    def __init__(self, gate):
        self.gate = gate

    async def new_page(self):
        return FakePage(self.gate)

    async def close(self):
        pass


class FakeBrowser:
    def __init__(self, gate=None):
        self.connected = True
        self.closed = False
        self.gate = gate

    def is_connected(self):
        return self.connected

    async def new_context(self, **_kwargs):
        return FakeContext(self.gate)

    async def close(self):
        self.closed = True
        self.connected = False


class FakePlaywright:
    def __init__(self):
        self.stopped = False

    async def stop(self):
        self.stopped = True


class BrowserIdleTests(unittest.TestCase):
    def setUp(self):
        self._reset()
        self.launches: list[tuple[FakePlaywright, FakeBrowser]] = []
        self.gate: asyncio.Event | None = None

        async def fake_launch(_path):
            await asyncio.sleep(0.01)  # let concurrent callers pile up on the lock
            pw, browser = FakePlaywright(), FakeBrowser(self.gate)
            self.launches.append((pw, browser))
            research._browser_pgid = 12345
            return pw, browser

        patches = [
            mock.patch.object(research, "_launch_browser", side_effect=fake_launch),
            mock.patch.object(research, "_resolve_browser_path", return_value="/fake/chromium"),
            mock.patch.object(research.os, "killpg"),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self._reset)

    @staticmethod
    def _reset():
        research._playwright_browser = None
        research._playwright_instance = None
        research._browser_lock = None
        research._browser_pgid = None
        research._browser_users = 0
        research._idle_task = None

    def _env(self, timeout: str):
        return mock.patch.dict(os.environ, {"CREPE_BROWSER_IDLE_TIMEOUT": timeout})

    def test_idle_timeout_parsing(self):
        with self._env(""):
            self.assertEqual(research._browser_idle_timeout(), research.DEFAULT_BROWSER_IDLE_TIMEOUT)
        with self._env("0"):
            self.assertEqual(research._browser_idle_timeout(), 0.0)
        with self._env("2.5"):
            self.assertEqual(research._browser_idle_timeout(), 2.5)
        with self._env("-3"):
            self.assertEqual(research._browser_idle_timeout(), 0.0)
        with self._env("soon"):
            self.assertEqual(research._browser_idle_timeout(), research.DEFAULT_BROWSER_IDLE_TIMEOUT)

    def test_browser_closes_after_idle_and_relaunches(self):
        async def run():
            res = await research.fetch_webpage("https://example.org")
            self.assertEqual(res["content"], "page text")
            pw, browser = self.launches[0]
            await asyncio.sleep(0.15)
            self.assertTrue(browser.closed)
            self.assertTrue(pw.stopped)
            self.assertIsNone(research._playwright_browser)
            self.assertIsNone(research._browser_pgid)
            res = await research.fetch_webpage("https://example.org")
            self.assertEqual(res["content"], "page text")
            self.assertEqual(len(self.launches), 2)

        with self._env("0.05"):
            asyncio.run(run())

    def test_zero_timeout_keeps_browser(self):
        async def run():
            await research.fetch_webpage("https://example.org")
            await asyncio.sleep(0.1)
            self.assertFalse(self.launches[0][1].closed)
            self.assertIsNone(research._idle_task)

        with self._env("0"):
            asyncio.run(run())

    def test_running_fetch_is_not_closed(self):
        async def run():
            self.gate = asyncio.Event()
            slow = asyncio.create_task(research.fetch_webpage("https://example.org/slow"))
            await asyncio.sleep(0.02)
            # A quick fetch ends while the slow one is still loading.
            self.launches[0][1].gate = None
            await research.fetch_webpage("https://example.org/fast")
            self.launches[0][1].gate = self.gate
            await asyncio.sleep(0.1)
            self.assertFalse(self.launches[0][1].closed)
            self.gate.set()
            self.assertEqual((await slow)["content"], "page text")
            await asyncio.sleep(0.1)
            self.assertTrue(self.launches[0][1].closed)

        with self._env("0.05"):
            asyncio.run(run())

    def test_concurrent_calls_share_one_launch(self):
        async def run():
            results = await asyncio.gather(*(research.fetch_webpage("https://example.org") for _ in range(5)))
            self.assertTrue(all(r["content"] == "page text" for r in results))
            self.assertEqual(len(self.launches), 1)

        with self._env("0"):
            asyncio.run(run())

    def test_disconnected_browser_is_relaunched(self):
        async def run():
            await research.fetch_webpage("https://example.org")
            pw, browser = self.launches[0]
            browser.connected = False  # simulated crash
            res = await research.fetch_webpage("https://example.org")
            self.assertEqual(res["content"], "page text")
            self.assertEqual(len(self.launches), 2)
            self.assertTrue(pw.stopped)

        with self._env("0"):
            asyncio.run(run())

    def test_lifespan_closes_browser(self):
        async def run():
            async with research.browser_lifespan(None):
                await research.fetch_webpage("https://example.org")
            pw, browser = self.launches[0]
            self.assertTrue(browser.closed)
            self.assertTrue(pw.stopped)
            self.assertIsNone(research._idle_task)

        with self._env("60"):
            asyncio.run(run())


if __name__ == "__main__":
    unittest.main(verbosity=2)
