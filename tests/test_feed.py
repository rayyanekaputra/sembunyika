import json
import unittest

from sembunyika import feed
from sembunyika.feed import ALIVE, DEAD, TESTING, UNKNOWN, Filter, Proxy

from .fakes import IpServer


def p(url, state=UNKNOWN, ms=None, leaks=False, country=""):
    x = feed.parse_line(url)
    x.state, x.latency_ms, x.leaks, x.country = state, ms, leaks, country
    return x


class Parsing(unittest.TestCase):
    def test_text(self):
        text = "socks5://1.2.3.4:1080\n\n# note\njunk\nhttp://5.6.7.8:80\nsocks5://1.2.3.4:1080\nftp://9.9.9.9:21\n"
        got = feed.parse_text(text)
        self.assertEqual([x.url for x in got], ["socks5://1.2.3.4:1080", "http://5.6.7.8:80"])

    def test_default_protocol(self):
        self.assertEqual(feed.parse_text("1.2.3.4:1080"), [])
        self.assertEqual(feed.parse_text("1.2.3.4:1080", "socks4")[0].url, "socks4://1.2.3.4:1080")

    def test_json(self):
        data = {"proxies": [
            {"protocol": "socks5", "ip": "1.2.3.4", "port": 1080, "ip_data": {"countryCode": "SG"}},
            {"protocol": "http", "ip": "5.6.7.8", "port": "8080", "ip_data": None},
            {"protocol": "ftp", "ip": "9.9.9.9", "port": 21},
            {"protocol": "http", "ip": "9.9.9.9", "port": "x"},
            {"protocol": "socks5", "ip": "1.2.3.4", "port": 1080},
        ]}
        got = feed.parse_any(json.dumps(data))
        self.assertEqual([(x.url, x.country) for x in got], [("socks5://1.2.3.4:1080", "sg"), ("http://5.6.7.8:8080", "")])

    def test_ipv6_address(self):
        x = feed.parse_line("socks5://[2001:db8::1]:1080")
        self.assertEqual((x.host, x.address), ("2001:db8::1", "[2001:db8::1]:1080"))

    def test_copy_formats(self):
        texts = [t for t, _ in feed.copy_formats(feed.parse_line("socks5://1.2.3.4:1080"))]
        self.assertEqual(texts, ["socks5://1.2.3.4:1080", "1.2.3.4:1080", "socks5 1.2.3.4 1080"])


class Ranking(unittest.TestCase):
    def test_order(self):
        items = [
            p("http://1.0.0.1:1", DEAD), p("http://1.0.0.2:1", ALIVE, 500),
            p("http://1.0.0.3:1", TESTING), p("http://1.0.0.4:1", ALIVE, 100, leaks=True),
            p("http://1.0.0.5:1", ALIVE, 200), p("http://1.0.0.6:1"),
        ]
        self.assertEqual([x.host[-1] for x in feed.ranked(items)], list("524361"))

    def test_best_skips_leaks(self):
        items = [p("http://1.0.0.1:1", ALIVE, 50, leaks=True), p("http://1.0.0.2:1", ALIVE, 90)]
        self.assertEqual(feed.best(items).host, "1.0.0.2")
        self.assertIsNone(feed.best([p("http://1.0.0.1:1", DEAD)]))

    def test_filter(self):
        items = [p("socks5://1.2.3.4:1080", country="sg"), p("http://5.6.7.8:80", country="id")]
        self.assertEqual(len(feed.ranked(items, Filter("socks5"))), 1)
        self.assertEqual(feed.ranked(items, Filter(text="ID"))[0].host, "5.6.7.8")
        self.assertEqual(feed.ranked(items, Filter(text="1.2.3"))[0].host, "1.2.3.4")
        self.assertEqual(feed.ranked(items, Filter(text=":80"))[0].host, "5.6.7.8")

    def test_next_protocol(self):
        f = Filter()
        seen = []
        for _ in range(4):
            f.next_protocol()
            seen.append(f.protocol)
        self.assertEqual(seen, ["http", "socks4", "socks5", None])

    def test_merge_keeps_results(self):
        old = [p("http://1.0.0.1:1", ALIVE, 80)]
        new = [Proxy("http", "1.0.0.1", 1, "us"), Proxy("http", "1.0.0.2", 1)]
        got = feed.merge(old, new)
        self.assertIs(got[0], old[0])
        self.assertEqual((got[0].country, got[1].state), ("us", UNKNOWN))


class Fetch(unittest.IsolatedAsyncioTestCase):
    async def test_fetch_text_and_json(self):
        for body in ("socks5://1.2.3.4:1080\nhttp://5.6.7.8:80\n",
                     json.dumps({"proxies": [{"protocol": "http", "ip": "1.1.1.1", "port": 80}]})):
            s = await IpServer(body).start()
            try:
                got = await feed.fetch(f"http://127.0.0.1:{s.port}/list", 5)
                self.assertTrue(got)
            finally:
                await s.stop()

    async def test_fetch_error_status(self):
        s = await IpServer("nope", status=503).start()
        try:
            with self.assertRaisesRegex(ConnectionError, "503"):
                await feed.fetch(f"http://127.0.0.1:{s.port}/", 5)
        finally:
            await s.stop()


if __name__ == "__main__":
    unittest.main()
