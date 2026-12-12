import asyncio
import unittest

from sembunyika import relay, upstream
from sembunyika.feed import Proxy
from sembunyika.upstream import Upstream

from .fakes import DeadPort, IpServer, Socks5Proxy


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


if __name__ == "__main__":
    unittest.main()
