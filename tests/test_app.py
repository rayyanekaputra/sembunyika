"""the tui, driven by textual's pilot (no network: proxies are injected)."""

import unittest
from unittest import mock

from sembunyika import app as app_mod
from sembunyika.app import Sembunyika
from sembunyika.feed import ALIVE, DEAD, Proxy
from sembunyika.widgets.copy_menu import CopyMenu


def sample():
    a = Proxy("socks5", "128.199.202.122", 1080, "sg", state=ALIVE, latency_ms=394)
    b = Proxy("http", "103.65.237.92", 5678, "id", state=ALIVE, latency_ms=335)
    c = Proxy("socks4", "68.1.210.189", 4145, "us", state=DEAD)
    return [a, b, c]


def screen_text(app) -> str:
    return "\n".join(s.text for s in app.screen._compositor.render_strips())


class Tui(unittest.IsolatedAsyncioTestCase):
    async def run_app(self, size=(110, 32)):
        app = Sembunyika(network=False)
        self.ctx = app.run_test(size=size)
        pilot = await self.ctx.__aenter__()
        self.addAsyncCleanup(self.ctx.__aexit__, None, None, None)
        await pilot.pause()
        app.proxies = sample()
        app.main.plist.set_proxies(app.proxies)
        await pilot.pause()
        return app, pilot

    async def test_layout(self):
        app, _ = await self.run_app()
        text = screen_text(app)
        for part in ("sembunyika", "/\\_____/\\", "health", "real ip", "[ proxies ]",
                     "created by", "proxyscrape.com", "y copy", "q quit"):
            self.assertIn(part, text)
        # ranked: fastest alive first
        self.assertEqual(app.main.plist.selected().host, "103.65.237.92")

    async def test_move(self):
        app, pilot = await self.run_app()
        await pilot.press("down")
        self.assertEqual(app.main.plist.selected().host, "128.199.202.122")
        await pilot.press("down", "down", "down")
        self.assertEqual(app.main.plist.selected().host, "68.1.210.189")  # stops at the end
        await pilot.press("up")
        self.assertEqual(app.main.plist.selected().host, "128.199.202.122")

    async def test_protocol_filter(self):
        app, pilot = await self.run_app()
        await pilot.press("p", "p", "p")  # all → http → socks4 → socks5
        self.assertEqual([p.protocol for p in app.main.plist.rows], ["socks5"])
        await pilot.press("p")
        self.assertEqual(len(app.main.plist.rows), 3)

    async def test_text_filter(self):
        app, pilot = await self.run_app()
        await pilot.press("slash")
        self.assertIn("enter done", screen_text(app))
        await pilot.press("s", "g", "enter")
        self.assertEqual([p.country for p in app.main.plist.rows], ["sg"])
        self.assertIn("filter sg", screen_text(app))
        self.assertIn("y copy", screen_text(app))  # footer back after closing

    async def test_copy_menu(self):
        app, pilot = await self.run_app()
        with mock.patch.object(app_mod, "copy_text") as copied:
            await pilot.press("y")
            self.assertIsInstance(app.screen, CopyMenu)
            text = screen_text(app)
            self.assertIn("http://103.65.237.92:5678", text)
            self.assertIn("proxychains line", text)
            await pilot.press("down", "enter")
            copied.assert_called_once_with(app, "103.65.237.92:5678")

    async def test_tabs(self):
        app, pilot = await self.run_app()
        await pilot.press("tab")
        text = screen_text(app)
        self.assertIn("[ apps ]", text)
        self.assertIn("nothing launched yet", text)
        self.assertNotIn("y copy", text)  # footer only lists keys that work
        await pilot.press("y")
        self.assertNotIsInstance(app.screen, CopyMenu)
        await pilot.press("tab")
        self.assertIn("[ proxies ]", screen_text(app))

    async def test_small_terminal_hides_art(self):
        app, _ = await self.run_app(size=(70, 24))
        self.assertNotIn("/\\_____/\\", screen_text(app))
        self.assertIn("health", screen_text(app))

    async def test_dead_shows_reason(self):
        app, pilot = await self.run_app()
        app.proxies[2].error = "timed out"
        await pilot.press("end")
        self.assertIn("timed out", screen_text(app))


if __name__ == "__main__":
    unittest.main()
