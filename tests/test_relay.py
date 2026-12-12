import asyncio
import unittest

from sembunyika import relay, upstream
from sembunyika.feed import Proxy
from sembunyika.upstream import Upstream

from .fakes import DeadPort, HttpProxy, IpServer, Socks5Proxy, pipe


class Relay(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.ip = await IpServer("198.51.100.9").start()
        self.proxy_a = await Socks5Proxy().start()
        self.proxy_b = await Socks5Proxy().start()
        self.events = []
        self.relay = relay.Relay(on_event=lambda r, c: self.events.append((r.app, c.status)), connect_timeout=3)

    async def asyncTearDown(self):
        await self.relay.stop()
        for s in (self.ip, self.proxy_a, self.proxy_b):
            await s.stop()

    def via(self, route):
        return Upstream("socks5", "127.0.0.1", route.port)

    async def get(self, route, host="127.0.0.1"):
        return await upstream.http_get(f"http://{host}:{self.ip.port}/", 5, via=self.via(route))

    async def test_forwards_and_records(self):
        route = await self.relay.add("firefox", Proxy("socks5", "127.0.0.1", self.proxy_a.port))
        r = await self.get(route)
        self.assertEqual(r.text(), "198.51.100.9")
        await asyncio.sleep(0.05)
        c = route.conns[0]
        self.assertEqual((c.app, c.host, c.port, c.status), ("firefox", "127.0.0.1", self.ip.port, "ok"))
        self.assertGreater(c.up, 0)
        self.assertGreater(c.down, 0)
        self.assertIsNotNone(c.ended)
        self.assertEqual(self.events[0], ("firefox", "opening"))
        self.assertEqual(self.events[-1], ("firefox", "ok"))

    async def test_domain_goes_to_proxy(self):
        route = await self.relay.add("app", Proxy("socks5", "127.0.0.1", self.proxy_a.port))
        await self.get(route, host="localhost")
        self.assertIn(("localhost", self.ip.port), self.proxy_a.seen)  # the proxy resolved it

    async def test_two_apps_two_proxies(self):
        a = await self.relay.add("a", Proxy("socks5", "127.0.0.1", self.proxy_a.port))
        b = await self.relay.add("b", Proxy("socks5", "127.0.0.1", self.proxy_b.port))
        self.assertNotEqual(a.port, b.port)
        await asyncio.gather(self.get(a), self.get(b))
        self.assertEqual(len(self.proxy_a.seen), 2)  # greeting + target, once each
        self.assertEqual(len(self.proxy_b.seen), 2)

    async def test_dead_proxy_never_goes_direct(self):
        route = await self.relay.add("app", Proxy("socks5", "127.0.0.1", await DeadPort.get()))
        with self.assertRaisesRegex(upstream.ProxyError, "connection refused|general failure"):
            await self.get(route)
        await asyncio.sleep(0.05)
        self.assertTrue(route.conns[0].status.startswith("failed"))
        self.assertEqual(self.ip.seen, [])  # the target was never reached

    async def test_rejects_other_commands(self):
        route = await self.relay.add("app", Proxy("socks5", "127.0.0.1", self.proxy_a.port))
        reader, writer = await asyncio.open_connection("127.0.0.1", route.port)
        writer.write(b"\x05\x01\x00")
        self.assertEqual(await reader.readexactly(2), b"\x05\x00")
        writer.write(b"\x05\x03\x00\x01\x7f\x00\x00\x01\x00\x35")  # udp associate
        self.assertEqual((await reader.readexactly(10))[1], relay.CMD_UNSUPPORTED)
        writer.close()

    async def test_rejects_auth_only_clients(self):
        route = await self.relay.add("app", Proxy("socks5", "127.0.0.1", self.proxy_a.port))
        reader, writer = await asyncio.open_connection("127.0.0.1", route.port)
        writer.write(b"\x05\x01\x02")
        self.assertEqual(await reader.readexactly(2), b"\x05\xff")
        writer.close()

    async def test_remove_closes_port(self):
        route = await self.relay.add("app", Proxy("socks5", "127.0.0.1", self.proxy_a.port))
        await self.relay.remove(route)
        with self.assertRaises(OSError):
            await asyncio.open_connection("127.0.0.1", route.port)
        self.assertEqual(self.relay.routes, [])


class PlainHttpFallback(unittest.IsolatedAsyncioTestCase):
    def test_absolute_request(self):
        head = b"GET /a?b=1 HTTP/1.1\r\nHost: x.io\r\nConnection: keep-alive\r\nProxy-Connection: x\r\n\r\n"
        out = relay.absolute_request(head, "x.io", 80, "dTpw")
        self.assertTrue(out.startswith(b"GET http://x.io/a?b=1 HTTP/1.1\r\n"))
        self.assertIn(b"Connection: close\r\n", out)
        self.assertNotIn(b"keep-alive", out)
        self.assertNotIn(b"Proxy-Connection", out)
        self.assertIn(b"Proxy-Authorization: Basic dTpw\r\n", out)
        self.assertTrue(out.endswith(b"\r\n\r\n"))
        self.assertIn(b"http://x.io:8080/", relay.absolute_request(b"GET / HTTP/1.1\r\n\r\n", "x.io", 8080))

    async def test_port_80_through_connect_refusing_proxy(self):
        ip = await IpServer("198.51.100.9").start()
        # the fake ip server listens on a random port; pretend it is port 80
        proxy = await HttpProxyMapping(ip.port).start()
        r = relay.Relay(connect_timeout=3)
        try:
            route = await r.add("app", Proxy("http", "127.0.0.1", proxy.port))
            resp = await upstream.http_get("http://web.test/", 5, via=Upstream("socks5", "127.0.0.1", route.port))
            self.assertEqual(resp.text(), "198.51.100.9")
            self.assertTrue(proxy.seen[-1].startswith(b"GET http://web.test/ HTTP/1.1"))
            await asyncio.sleep(0.05)
            self.assertEqual(route.conns[0].status, "ok")
        finally:
            await r.stop()
            await proxy.stop()
            await ip.stop()


class HttpProxyMapping(HttpProxy):
    """refuses CONNECT to port 80 and sends every GET to one local port."""

    def __init__(self, real_port):
        super().__init__(connect_ports={443})
        self.real_port = real_port

    async def handle(self, reader, writer):
        try:
            head = await reader.readuntil(b"\r\n\r\n")
            self.seen.append(head)
            if head.startswith(b"CONNECT"):
                writer.write(b"HTTP/1.1 403 Forbidden\r\n\r\n")
                return
            path = head.split(b" ")[1].split(b"/", 3)[-1]
            r2, w2 = await asyncio.open_connection("127.0.0.1", self.real_port)
            w2.write(head.replace(head.split(b" ")[1], b"/" + path, 1))
            await w2.drain()
            await pipe(r2, writer)
        finally:
            writer.close()



class KillSwitch(unittest.IsolatedAsyncioTestCase):
    """a proxy that dies mid-session: block (default) or fail over."""

    async def asyncSetUp(self):
        self.ip = await IpServer("198.51.100.9").start()
        self.good = await Socks5Proxy().start()
        self.dead_port = await DeadPort.get()
        self.dead_events = []

    async def asyncTearDown(self):
        if getattr(self, "relay", None):
            await self.relay.stop()
        await self.ip.stop()
        await self.good.stop()

    def make(self, nxt=None):
        async def check(proxy):
            return proxy.port != self.dead_port

        self.relay = relay.Relay(connect_timeout=2, check=check, pick_next=lambda r: nxt,
                                 on_dead=self.dead_events.append)

    async def hit(self, route, n):
        for _ in range(n):
            try:
                await upstream.http_get(f"http://127.0.0.1:{self.ip.port}/", 3,
                                        via=Upstream("socks5", "127.0.0.1", route.port))
            except (ConnectionError, OSError):
                pass
        await asyncio.sleep(0.1)  # let the background check finish

    async def test_blocks_after_proxy_dies(self):
        self.make()
        route = await self.relay.add("firefox", Proxy("socks5", "127.0.0.1", self.dead_port))
        await self.hit(route, relay.SUSPECT_AFTER)
        self.assertTrue(route.dead)
        self.assertEqual(self.dead_events, [route])
        await self.hit(route, 1)
        last = [c for c in route.conns if not c.note][-1]
        self.assertEqual(last.status, "blocked: proxy dead")
        self.assertTrue(any(c.note.startswith("proxy dead") for c in route.conns))
        self.assertEqual(self.ip.seen, [])  # never reached directly

    async def test_alive_after_check_keeps_going(self):
        self.make()
        route = await self.relay.add("app", Proxy("socks5", "127.0.0.1", self.good.port))
        route.fails = relay.SUSPECT_AFTER  # pretend there were failures
        self.relay.proxy_failed(route)
        await asyncio.sleep(0.05)
        self.assertFalse(route.dead)
        self.assertEqual(route.fails, 0)

    async def test_failover_switches(self):
        nxt = Proxy("socks5", "127.0.0.1", self.good.port)
        self.make(nxt)
        route = await self.relay.add("app", Proxy("socks5", "127.0.0.1", self.dead_port))
        route.failover = True
        await self.hit(route, relay.SUSPECT_AFTER)
        self.assertIs(route.proxy, nxt)
        self.assertFalse(route.dead)
        self.assertTrue(any(c.note.startswith("switched") for c in route.conns))
        await self.hit(route, 1)
        self.assertEqual([c for c in route.conns if not c.note][-1].status, "ok")
        self.assertEqual(self.dead_events, [])

    async def test_failover_with_nothing_left_blocks(self):
        self.make(None)
        route = await self.relay.add("app", Proxy("socks5", "127.0.0.1", self.dead_port))
        route.failover = True
        await self.hit(route, relay.SUSPECT_AFTER)
        self.assertTrue(route.dead)
        self.assertTrue(any("no other working proxy" in c.note for c in route.conns))

    async def test_manual_fail_over(self):
        nxt = Proxy("socks5", "127.0.0.1", self.good.port)
        self.make(nxt)
        route = await self.relay.add("app", Proxy("socks5", "127.0.0.1", self.dead_port))
        route.dead = True
        self.assertTrue(self.relay.fail_over(route))
        await self.hit(route, 1)
        self.assertEqual([c for c in route.conns if not c.note][-1].status, "ok")

    def test_proxy_level(self):
        self.assertFalse(relay.proxy_level(upstream.ProxyError("socks5: host unreachable")))
        self.assertTrue(relay.proxy_level(upstream.ProxyError("proxy closed the connection")))


class DnsOverHttps(unittest.IsolatedAsyncioTestCase):
    async def test_tcp_dns_answered_via_doh_through_proxy(self):
        answer = b"\x2b\x4d\x01\x00fake-answer"  # ascii only: the fake server sends utf-8
        doh = await IpServer(answer.decode("latin-1")).start()
        proxy = await HttpProxy().start()
        r = relay.Relay(connect_timeout=3)
        r.doh_url = f"http://127.0.0.1:{doh.port}/dns-query"
        try:
            route = await r.add("app", Proxy("http", "127.0.0.1", proxy.port))
            route.dns_host = "1.1.1.1"
            reader, writer = await upstream.open_via(Upstream("socks5", "127.0.0.1", route.port), "1.1.1.1", 53, 5)
            query = b"\xab\xcd\x01\x00query"
            writer.write(len(query).to_bytes(2, "big") + query)
            n = int.from_bytes(await reader.readexactly(2), "big")
            self.assertEqual(await reader.readexactly(n), answer)
            writer.close()
            self.assertTrue(doh.seen[0].startswith(b"POST /dns-query"))
            self.assertIn(b"application/dns-message", doh.seen[0])
            self.assertTrue(any(h.startswith(b"POST http://127.0.0.1") for h in proxy.seen))  # via the proxy
        finally:
            await r.stop()
            await proxy.stop()
            await doh.stop()


if __name__ == "__main__":
    unittest.main()
