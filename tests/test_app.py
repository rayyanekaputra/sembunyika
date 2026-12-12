"""the tui, driven by textual's pilot (no network: proxies are injected)."""

import unittest
from unittest import mock

from sembunyika import app as app_mod
from sembunyika.app import Sembunyika
from sembunyika.feed import ALIVE, DEAD, Proxy
from sembunyika.launch import Browser, Launched
from sembunyika.relay import Conn, Route
from sembunyika.widgets.apps_list import Running
from sembunyika.widgets.copy_menu import CopyMenu
from sembunyika.widgets.launch_screen import LaunchScreen
from sembunyika.widgets.log_screen import LogScreen


def sample():
    a = Proxy("socks5", "128.199.202.122", 1080, "sg", state=ALIVE, latency_ms=394)
    b = Proxy("http", "103.65.237.92", 5678, "id", state=ALIVE, latency_ms=335)
    c = Proxy("socks4", "68.1.210.189", 4145, "us", state=DEAD)
    return [a, b, c]


def screen_text(app) -> str:
    return "\n".join(s.text for s in app.screen._compositor.render_strips())


class Tilde(unittest.TestCase):
    def test_tilde(self):
        from pathlib import Path
        self.assertEqual(app_mod.tilde(Path.home() / ".cache" / "x.log"), "~/.cache/x.log")
        self.assertEqual(app_mod.tilde(Path("/tmp/x.log")), "/tmp/x.log")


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
        for part in ("sembunyika", "/\\_____/\\", "health", "real ip", "tun2socks", "[ proxies ]",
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

    async def test_copy_without_clipboard_tool_warns(self):
        app, pilot = await self.run_app()
        with mock.patch.object(app_mod, "copy_text", return_value=None), \
             mock.patch.object(app.main, "notify") as notify:
            await pilot.press("y", "enter")
            msg, kw = notify.call_args.args[0], notify.call_args.kwargs
            self.assertIn("wl-clipboard", msg)
            self.assertEqual(kw["severity"], "warning")

    async def test_detail_follows_cursor(self):
        app, pilot = await self.run_app(size=(160, 32))
        text = screen_text(app)
        self.assertIn("http://103.65.237.92:5678", text)  # panel title
        self.assertIn("country   id", text)
        await pilot.press("down")
        self.assertIn("socks5://128.199.202.122:1080", screen_text(app))
        self.assertIn("country   sg", screen_text(app))

    async def test_detail_used_by(self):
        app, pilot = await self.run_app(size=(160, 32))
        self.assertIn("nothing yet", screen_text(app))
        route = await app.relay.add("firefox", app.proxies[1])  # the selected one
        b = Browser("firefox", ["/bin/true"], "firefox")
        app.main.alist.apps.append(Running("firefox", route, Launched(b, profile=__import__("pathlib").Path("/nonexistent"))))
        app.main.apps_changed()
        await pilot.pause()
        self.assertIn("used by   firefox", screen_text(app))

    async def test_detail_hidden_when_narrow(self):
        app, _ = await self.run_app(size=(110, 32))
        self.assertFalse(app.main.query_one("#detail").display)
        self.assertTrue(app.main.plist.inline_error)
        app, _ = await self.run_app(size=(160, 32))
        self.assertTrue(app.main.query_one("#detail").display)
        self.assertFalse(app.main.plist.inline_error)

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

    async def test_enter_opens_launch_dialog(self):
        app, pilot = await self.run_app()
        app.browsers = ["firefox", "chrome"]
        with mock.patch.object(Sembunyika, "launch_browser") as launched:
            await pilot.press("enter")
            self.assertIsInstance(app.screen, LaunchScreen)
            text = screen_text(app)
            self.assertIn("http 103.65.237.92:5678", text)
            self.assertIn("auto: browser", text)
            await pilot.press("down", "enter")
            launched.assert_called_once_with("chrome", app.proxies[1], False, False)

    async def test_dead_proxy_not_launched(self):
        app, pilot = await self.run_app()
        await pilot.press("end", "enter")
        self.assertNotIsInstance(app.screen, LaunchScreen)

    async def test_add_uses_best_proxy(self):
        app, pilot = await self.run_app()
        app.browsers = ["firefox"]
        await pilot.press("tab", "a")
        self.assertIsInstance(app.screen, LaunchScreen)
        self.assertIs(app.screen.proxy, app.proxies[1])  # fastest alive

    async def test_apps_tab_and_live_log(self):
        app, pilot = await self.run_app()
        route = Route("firefox", app.proxies[0], port=40000)
        c = Conn(1, "firefox", "youtube.com", 443, app.proxies[0].url, up=12000, down=340000, status="ok")
        c.ended = c.started + 2.1
        bad = Conn(2, "firefox", "telemetry.mozilla.org", 443, app.proxies[0].url, status="failed: proxy timed out")
        route.conns += [c, bad]
        b = Browser("firefox", ["/bin/true"], "firefox")
        app.main.alist.apps.append(Running("firefox", route, Launched(b, profile=__import__("pathlib").Path("/nonexistent"))))
        app.main.apps_changed()
        await pilot.press("tab")
        text = screen_text(app)
        self.assertIn("firefox", text)
        self.assertIn("2 conns", text)
        self.assertIn("relay · 1 app", text)
        await pilot.press("enter")
        self.assertIsInstance(app.screen, LogScreen)
        await pilot.pause(0.6)
        text = screen_text(app)
        self.assertIn("youtube.com:443", text)
        self.assertIn("332 KB", text)
        self.assertIn("failed: proxy timed out", text)
        await pilot.press("space")
        self.assertIn("paused", screen_text(app))
        await pilot.press("slash", "y", "o", "u", "enter")
        await pilot.pause(0.1)
        self.assertNotIn("telemetry", screen_text(app))
        await pilot.press("escape")
        self.assertIsInstance(app.screen, type(app.main))

    async def test_failover_toggle_in_dialog(self):
        app, pilot = await self.run_app()
        app.browsers = ["firefox"]
        with mock.patch.object(Sembunyika, "launch_browser") as launched:
            await pilot.press("enter", "right")
            self.assertIn("▸ failover", screen_text(app))
            await pilot.press("enter")
            launched.assert_called_once_with("firefox", app.proxies[1], True, False)

    async def test_dead_proxy_notice_and_fail_over(self):
        app, pilot = await self.run_app()
        route = await app.relay.add("firefox", app.proxies[0])
        b = Browser("firefox", ["/bin/true"], "firefox")
        app.main.alist.apps.append(Running("firefox", route, Launched(b, profile=__import__("pathlib").Path("/nonexistent"))))
        app.relay.proxy_dead(route)
        app.main.apps_changed()
        await pilot.press("tab")
        self.assertIn("✗ blocked", screen_text(app))
        await pilot.press("enter")
        await pilot.pause(0.6)
        text = screen_text(app)
        self.assertIn("! proxy dead (firefox) · press f to fail over", text)
        self.assertIn("f fail over", text)
        await pilot.press("f")
        await pilot.pause(0.6)
        self.assertFalse(route.dead)
        self.assertIs(route.proxy, app.proxies[1])  # the fastest other alive one
        self.assertIn("switched socks5://128.199.202.122:1080 → http://103.65.237.92:5678", screen_text(app))
        self.assertNotIn("press f to fail over", screen_text(app))

    async def test_other_command(self):
        app, pilot = await self.run_app()
        app.browsers = ["firefox"]
        with mock.patch.object(Sembunyika, "launch_command") as launched:
            await pilot.press("enter", "down")
            self.assertIn("other command", screen_text(app))
            for ch in "python3 -V":
                await pilot.press("space" if ch == " " else ch)
            await pilot.pause(0.1)
            self.assertIn("auto: preload", screen_text(app))
            await pilot.press("enter")
            launched.assert_called_once_with("python3 -V", app.proxies[1], False, False)

    async def test_other_command_refused(self):
        app, pilot = await self.run_app()
        app.browsers = []
        with mock.patch.object(Sembunyika, "launch_command") as launched:
            await pilot.press("enter")
            for ch in "nope-xyz":
                await pilot.press(ch)
            await pilot.pause(0.1)
            self.assertIn("can't run", screen_text(app))
            await pilot.press("enter")
            launched.assert_not_called()

    async def test_force_popup_without_root(self):
        app, pilot = await self.run_app()
        app.browsers = []
        from sembunyika.elf import Program
        from sembunyika.widgets.popups import ForcePopup
        with mock.patch("sembunyika.elf.inspect", return_value=Program("/x/httpx", "go")), \
                mock.patch("os.geteuid", return_value=1000):
            await pilot.press("enter")
            for ch in "httpx":
                await pilot.press(ch)
            await pilot.pause(0.1)
            self.assertIn("can't run", screen_text(app))
            await pilot.press("enter")
            self.assertIsInstance(app.screen, ForcePopup)
            text = screen_text(app)
            self.assertIn("! force mode needs root", text)
            self.assertIn("sudo sembunyika", text)
            await pilot.press("escape")
            self.assertNotIsInstance(app.screen, ForcePopup)

    async def test_inspect_toggle_and_rows(self):
        app, pilot = await self.run_app()
        app.browsers = ["chrome"]
        with mock.patch.object(Sembunyika, "launch_browser") as launched:
            await pilot.press("enter", "ctrl+t")
            self.assertIn("pinned apps will refuse", screen_text(app))
            await pilot.press("enter")
            launched.assert_called_once_with("chrome", app.proxies[1], False, True)
        from sembunyika.widgets.log_screen import conn_row
        c = Conn(1, "chrome", "", 0, "x", status="200 · 13 B", request="GET https://api.ipify.org/")
        self.assertIn("GET https://api.ipify.org/  200 · 13 B", conn_row(c).plain)
        bad = Conn(2, "chrome", "", 0, "x", status="refused: the app refused our certificate", request="tls bank.test")
        self.assertIn("refused", conn_row(bad).plain)


if __name__ == "__main__":
    unittest.main()
