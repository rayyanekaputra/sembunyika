import unittest

from sembunyika import tester
from sembunyika.feed import ALIVE, DEAD, Proxy

from .fakes import DeadPort, HttpProxy, IpServer, Socks4Proxy, Socks5Proxy

EXIT = "203.0.113.7"


class Tester(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.ip = await IpServer(EXIT).start()
        self.url = f"http://127.0.0.1:{self.ip.port}/"
        self.servers = [self.ip]

    async def asyncTearDown(self):
        for s in self.servers:
            await s.stop()

    async def proxy(self, server, protocol):
        self.servers.append(await server.start())
        return Proxy(protocol, "127.0.0.1", server.port)

    async def test_each_protocol(self):
        for server, protocol in ((Socks5Proxy(), "socks5"), (Socks4Proxy(), "socks4"), (HttpProxy(), "http")):
            px = await self.proxy(server, protocol)
            await tester.test_proxy(px, real="192.0.2.1", timeout=5, url=self.url, leak_url=self.url)
            self.assertEqual((px.state, px.exit_ip, px.leaks), (ALIVE, EXIT, False), protocol)
            self.assertGreater(px.latency_ms, 0)

    async def test_chunked(self):
        ip = await IpServer(EXIT, chunked=True).start()
        self.servers.append(ip)
        px = await self.proxy(Socks5Proxy(), "socks5")
        await tester.test_proxy(px, timeout=5, url=f"http://127.0.0.1:{ip.port}/")
        self.assertEqual(px.exit_ip, EXIT)

    async def test_leak(self):
        px = await self.proxy(Socks5Proxy(), "socks5")
        await tester.test_proxy(px, real=EXIT, timeout=5, url=self.url)
        self.assertEqual((px.state, px.leaks), (ALIVE, True))

    async def test_not_an_ip(self):
        ip = await IpServer("<html>hi</html>").start()
        self.servers.append(ip)
        px = await self.proxy(HttpProxy(), "http")
        await tester.test_proxy(px, timeout=5, url=f"http://127.0.0.1:{ip.port}/")
        self.assertEqual((px.state, px.error), (DEAD, "bad answer (not an ip)"))

    async def test_refused(self):
        px = Proxy("socks5", "127.0.0.1", await DeadPort.get())
        await tester.test_proxy(px, timeout=5, url=self.url)
        self.assertEqual((px.state, px.error, px.latency_ms), (DEAD, "connection refused", None))

    async def test_all_reports_each(self):
        good = await self.proxy(Socks5Proxy(), "socks5")
        bad = Proxy("socks5", "127.0.0.1", await DeadPort.get())
        seen = []
        await tester.test_all([good, bad], on_result=seen.append, concurrency=1, timeout=5, url=self.url)
        self.assertEqual({x.state for x in seen}, {ALIVE, DEAD})

    def test_parse_ip(self):
        self.assertEqual(tester.parse_ip(" 1.2.3.4\n"), "1.2.3.4")
        with self.assertRaises(ValueError):
            tester.parse_ip("nope")


class TransparentHttp(unittest.IsolatedAsyncioTestCase):
    async def test_plain_http_leak(self):
        tunnel = await IpServer(EXIT).start()  # what the tunnelled test sees
        plain = await IpServer("192.0.2.1").start()  # plain http shows the real ip
        proxy = await HttpProxy().start()
        try:
            px = Proxy("http", "127.0.0.1", proxy.port)
            await tester.test_proxy(px, real="192.0.2.1", timeout=5, url=f"http://127.0.0.1:{tunnel.port}/",
                                    leak_url=f"http://127.0.0.1:{plain.port}/")
            self.assertEqual((px.state, px.exit_ip, px.leaks), (ALIVE, EXIT, True))
        finally:
            for s in (tunnel, plain, proxy):
                await s.stop()

    async def test_socks_skips_plain_check(self):
        tunnel = await IpServer(EXIT).start()
        plain = await IpServer("192.0.2.1").start()
        proxy = await Socks5Proxy().start()
        try:
            px = Proxy("socks5", "127.0.0.1", proxy.port)
            await tester.test_proxy(px, real="192.0.2.1", timeout=5, url=f"http://127.0.0.1:{tunnel.port}/",
                                    leak_url=f"http://127.0.0.1:{plain.port}/")
            self.assertFalse(px.leaks)
            self.assertEqual(plain.seen, [])
        finally:
            for s in (tunnel, plain, proxy):
                await s.stop()


if __name__ == "__main__":
    unittest.main()
