import asyncio
import unittest

from sembunyika import upstream
from sembunyika.upstream import ProxyError, Upstream

from .fakes import HttpProxy, IpServer, Socks4Proxy, Socks5Proxy


class Bytes(unittest.TestCase):
    """request bytes, checked against rfc 1928 / 1929 and socks4a."""

    def test_socks5_greeting(self):
        self.assertEqual(upstream.socks5_greeting(False), b"\x05\x01\x00")
        self.assertEqual(upstream.socks5_greeting(True), b"\x05\x02\x00\x02")

    def test_socks5_auth(self):
        self.assertEqual(upstream.socks5_auth("ab", "xyz"), b"\x01\x02ab\x03xyz")
        with self.assertRaises(ValueError):
            upstream.socks5_auth("a" * 256, "")

    def test_socks5_connect_domain(self):
        self.assertEqual(
            upstream.socks5_connect("example.com", 443),
            b"\x05\x01\x00\x03\x0bexample.com\x01\xbb",
        )

    def test_socks5_connect_ipv4_ipv6(self):
        self.assertEqual(upstream.socks5_connect("1.2.3.4", 80), b"\x05\x01\x00\x01\x01\x02\x03\x04\x00\x50")
        self.assertEqual(upstream.socks5_connect("::1", 80)[:4], b"\x05\x01\x00\x04")
        self.assertEqual(len(upstream.socks5_connect("::1", 80)), 4 + 16 + 2)

    def test_socks4a(self):
        self.assertEqual(upstream.socks4a_connect("1.2.3.4", 80), b"\x04\x01\x00\x50\x01\x02\x03\x04\x00")
        self.assertEqual(
            upstream.socks4a_connect("a.io", 80, "me"),
            b"\x04\x01\x00\x50\x00\x00\x00\x01me\x00a.io\x00",
        )

    def test_http_connect(self):
        req = upstream.http_connect_request("a.io", 443, "u", "p")
        self.assertTrue(req.startswith(b"CONNECT a.io:443 HTTP/1.1\r\n"))
        self.assertIn(b"Proxy-Authorization: Basic dTpw\r\n", req)
        self.assertTrue(req.endswith(b"\r\n\r\n"))

    def test_parse(self):
        self.assertEqual(Upstream.parse("socks5h://u:p@1.2.3.4:1080"), Upstream("socks5", "1.2.3.4", 1080, "u", "p"))
        self.assertEqual(Upstream.parse("1.2.3.4:8080").protocol, "http")
        for bad in ("ftp://1.2.3.4:21", "socks5://1.2.3.4", "socks5://:80"):
            with self.assertRaises(ValueError):
                Upstream.parse(bad)


class Chunked(unittest.TestCase):
    def test_decode(self):
        self.assertEqual(upstream.decode_chunked(b"4\r\nwiki\r\n5;x=y\r\npedia\r\n0\r\n\r\n"), b"wikipedia")

    def test_broken(self):
        for bad in (b"zz\r\nab\r\n0\r\n\r\n", b"9\r\nab\r\n", b"4\r\nwiki"):
            with self.assertRaises(ProxyError):
                upstream.decode_chunked(bad)


class Live(unittest.IsolatedAsyncioTestCase):
    """real connections through fake proxies on 127.0.0.1."""

    async def asyncSetUp(self):
        self.ip = await IpServer("198.51.100.9").start()
        self.url = f"http://127.0.0.1:{self.ip.port}/"
        self.servers = [self.ip]

    async def asyncTearDown(self):
        for s in self.servers:
            await s.stop()

    async def start(self, server):
        self.servers.append(await server.start())
        return server

    async def test_direct(self):
        r = await upstream.http_get(self.url, 5)
        self.assertEqual((r.status, r.text()), (200, "198.51.100.9"))

    async def test_chunked_body(self):
        ip = await self.start(IpServer("198.51.100.10", chunked=True))
        r = await upstream.http_get(f"http://127.0.0.1:{ip.port}/", 5)
        self.assertEqual(r.text(), "198.51.100.10")

    async def test_socks5(self):
        p = await self.start(Socks5Proxy())
        r = await upstream.http_get(self.url, 5, via=Upstream("socks5", "127.0.0.1", p.port))
        self.assertEqual(r.text(), "198.51.100.9")
        self.assertEqual(p.seen[0], b"\x05\x01\x00")

    async def test_socks5_login(self):
        p = await self.start(Socks5Proxy(login=("me", "pw")))
        r = await upstream.http_get(self.url, 5, via=Upstream("socks5", "127.0.0.1", p.port, "me", "pw"))
        self.assertEqual(r.text(), "198.51.100.9")
        with self.assertRaisesRegex(ProxyError, "login failed"):
            await upstream.http_get(self.url, 5, via=Upstream("socks5", "127.0.0.1", p.port, "me", "no"))
        with self.assertRaisesRegex(ProxyError, "no acceptable"):
            await upstream.http_get(self.url, 5, via=Upstream("socks5", "127.0.0.1", p.port))

    async def test_socks5_refused(self):
        p = await self.start(Socks5Proxy(reply=5))
        with self.assertRaisesRegex(ProxyError, "connection refused"):
            await upstream.http_get(self.url, 5, via=Upstream("socks5", "127.0.0.1", p.port))

    async def test_socks5_sends_domain(self):
        p = await self.start(Socks5Proxy())
        r = await upstream.http_get(f"http://localhost:{self.ip.port}/", 5, via=Upstream("socks5", "127.0.0.1", p.port))
        self.assertEqual(r.status, 200)
        self.assertEqual(p.seen[1], ("localhost", self.ip.port))  # resolved by the proxy, not us

    async def test_socks4(self):
        p = await self.start(Socks4Proxy())
        r = await upstream.http_get(self.url, 5, via=Upstream("socks4", "127.0.0.1", p.port))
        self.assertEqual(r.text(), "198.51.100.9")

    async def test_socks4_rejected(self):
        p = await self.start(Socks4Proxy(accept=False))
        with self.assertRaisesRegex(ProxyError, "rejected"):
            await upstream.http_get(self.url, 5, via=Upstream("socks4", "127.0.0.1", p.port))

    async def test_http_absolute_get(self):
        p = await self.start(HttpProxy())
        r = await upstream.http_get(self.url, 5, via=Upstream("http", "127.0.0.1", p.port))
        self.assertEqual(r.text(), "198.51.100.9")
        self.assertTrue(p.seen[0].startswith(f"GET {self.url} HTTP/1.1".encode()))

    async def test_http_connect_tunnel(self):
        p = await self.start(HttpProxy())
        reader, writer = await upstream.open_via(Upstream("http", "127.0.0.1", p.port), "127.0.0.1", self.ip.port, 5)
        writer.write(b"GET / HTTP/1.1\r\nHost: x\r\n\r\n")
        status, headers = await upstream.read_head(reader)
        self.assertEqual((status, await upstream.read_body(reader, headers)), (200, b"198.51.100.9"))
        writer.close()

    async def test_timeout(self):
        async def silent(r, w):
            await asyncio.sleep(5)

        s = await asyncio.start_server(silent, "127.0.0.1", 0)
        port = s.sockets[0].getsockname()[1]
        try:
            with self.assertRaises(asyncio.TimeoutError):
                await upstream.http_get(self.url, 0.3, via=Upstream("socks5", "127.0.0.1", port))
        finally:
            s.close()


if __name__ == "__main__":
    unittest.main()
