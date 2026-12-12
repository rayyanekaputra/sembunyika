import unittest

from sembunyika import health

from .fakes import DeadPort, IpServer


class Health(unittest.TestCase):
    def test_tun(self):
        self.assertFalse(health.tun_present("/nonexistent/tun"))

    def test_browsers_on_path(self):
        found = health.find_browsers(which=lambda e: e in ("firefox", "brave-browser"), exists=lambda p: False)
        self.assertEqual(found, ["firefox", "brave"])

    def test_browsers_snap_and_flatpak(self):
        paths = {"/snap/bin/chromium", "/var/lib/flatpak/exports/bin/org.mozilla.firefox"}
        found = health.find_browsers(which=lambda e: None, exists=lambda p: p in paths)
        self.assertEqual(found, ["firefox", "chromium"])

    def test_local_checks_names(self):
        self.assertEqual([c.name for c in health.local_checks()], ["root", "tun", "ip", "browsers", "clipboard"])

    def test_hide_real_ip(self):
        c = health.Check("real ip", None, "36.1.2.3")
        self.assertEqual(health.shown_real_ip(c, {}).detail, "36.1.2.3")
        self.assertEqual(health.shown_real_ip(c, {"SEMBUNYIKA_HIDE_IP": "1"}).detail, "hidden")
        err = health.Check("real ip", False, "timed out")  # errors stay visible
        self.assertEqual(health.shown_real_ip(err, {"SEMBUNYIKA_HIDE_IP": "1"}).detail, "timed out")

    def test_clipboard(self):
        self.assertFalse(health.clipboard_check(lambda _: None).ok)
        self.assertIn("wl-clipboard", health.clipboard_check(lambda _: None).detail)
        c = health.clipboard_check(lambda n: "/usr/bin/xclip" if n == "xclip" else None)
        self.assertEqual((c.ok, c.detail), (True, "xclip"))


class Reachable(unittest.IsolatedAsyncioTestCase):
    async def test_up_and_down(self):
        s = await IpServer("ok").start()
        try:
            c = await health.endpoint_reachable(f"http://127.0.0.1:{s.port}/x?y=1", 5)
            self.assertEqual((c.name, c.ok), ("127.0.0.1", True))
        finally:
            await s.stop()
        c = await health.endpoint_reachable(f"http://127.0.0.1:{await DeadPort.get()}/", 5)
        self.assertFalse(c.ok)


if __name__ == "__main__":
    unittest.main()
