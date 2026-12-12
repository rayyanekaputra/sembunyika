import unittest
from unittest import mock

from sembunyika.feed import ALIVE, DEAD, TESTING, Proxy
from sembunyika.widgets.proxy_detail import detail_text, latency_bar


class Detail(unittest.TestCase):
    def test_alive(self):
        p = Proxy("socks5", "128.199.202.122", 1080, "sg", state=ALIVE, latency_ms=394,
                  exit_ip="128.199.202.122")
        t = detail_text(p, ["firefox", "curl"]).plain
        for part in ("country   sg", "394ms", "exit ip   128.199.202.122",
                     "● alive · no leak", "used by   firefox, curl"):
            self.assertIn(part, t)

    def test_leaks(self):
        p = Proxy("http", "45.12.30.1", 8080, "us", state=ALIVE, latency_ms=212,
                  exit_ip="36.1.2.3", leaks=True)
        t = detail_text(p, []).plain
        self.assertIn("! leaks ip", t)
        self.assertNotIn("no leak", t)
        self.assertIn("nothing yet", t)

    def test_dead_shows_full_error(self):
        err = "connection refused by the proxy after the socks5 handshake"
        p = Proxy("socks4", "68.1.210.189", 4145, state=DEAD, error=err)
        t = detail_text(p, []).plain
        self.assertIn("○ dead", t)
        self.assertIn(err, t)
        self.assertIn("country   ─", t)
        self.assertIn("exit ip   ─", t)

    def test_testing(self):
        t = detail_text(Proxy("http", "1.2.3.4", 80, state=TESTING), []).plain
        self.assertIn("latency   …", t)

    def test_none(self):
        self.assertIn("no proxy selected", detail_text(None, []).plain)

    def test_bar(self):
        self.assertEqual(latency_bar(10).plain, "▇▁▁▁▁▁▁▁")
        self.assertEqual(latency_bar(99999).plain, "▇" * 8)

    def test_hide_ip_masks_leaking_exit_ip(self):
        p = Proxy("http", "45.12.30.1", 8080, state=ALIVE, exit_ip="36.1.2.3", leaks=True)
        with mock.patch.dict("os.environ", {"SEMBUNYIKA_HIDE_IP": "1"}):
            t = detail_text(p, []).plain
        self.assertNotIn("36.1.2.3", t)
        self.assertIn("hidden", t)
