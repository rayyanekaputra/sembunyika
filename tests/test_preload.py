"""the real preload library, compiled and loaded into a child python."""

import asyncio
import shutil
import sys
import tempfile
import unittest

from sembunyika import launch, relay
from sembunyika.feed import Proxy

from .fakes import IpServer, Socks5Proxy

CHILD = r"""
import socket, sys
port = int(sys.argv[1])
s = socket.create_connection(("web.test", port), timeout=5)
s.sendall(b"GET / HTTP/1.1\r\nHost: web.test\r\nConnection: close\r\n\r\n")
print(s.recv(4096).split(b"\r\n\r\n", 1)[1].decode())
try:
    socket.socket(socket.AF_INET, socket.SOCK_DGRAM).sendto(b"x", ("192.0.2.53", 53))
    print("udp sent")
except OSError:
    print("udp blocked")
print(socket.getaddrinfo("web.test", 80, socket.AF_INET, socket.SOCK_STREAM)[0][4][0])
"""


@unittest.skipUnless(shutil.which("cc"), "needs a c compiler")
class Preload(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.cache = tempfile.mkdtemp()
        self.lib = await asyncio.to_thread(launch.preload_library, self.cache)
        self.ip = await IpServer("198.51.100.9").start()
        self.proxy = await Socks5Proxy(hosts={"web.test": "127.0.0.1"}).start()
        self.relay = relay.Relay(connect_timeout=3)

    async def asyncTearDown(self):
        await self.relay.stop()
        await self.ip.stop()
        await self.proxy.stop()
        shutil.rmtree(self.cache, ignore_errors=True)

    async def test_child_goes_through_relay(self):
        route = await self.relay.add("python", Proxy("socks5", "127.0.0.1", self.proxy.port))
        p = await asyncio.create_subprocess_exec(
            sys.executable, "-c", CHILD, str(self.ip.port),
            env=launch.preload_env(self.lib, route.port), stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        out, errs = await asyncio.wait_for(p.communicate(), 20)
        lines = out.decode().split()
        self.assertEqual(lines[0], "198.51.100.9", errs.decode())
        self.assertEqual(lines[1:3], ["udp", "blocked"])
        self.assertTrue(lines[3].startswith("240."))  # a fake address, never real dns
        # the proxy got the *name*: dns happened on the proxy side
        self.assertIn(("web.test", self.ip.port), self.proxy.seen)
        self.assertEqual(route.conns[0].host, "web.test")

    async def test_library_is_cached(self):
        again = await asyncio.to_thread(launch.preload_library, self.cache)
        self.assertEqual(again, self.lib)

    def test_env_keeps_existing_preload(self):
        env = launch.preload_env(self.lib, 1234, {"LD_PRELOAD": "/x/other.so"})
        self.assertEqual(env["LD_PRELOAD"], f"{self.lib} /x/other.so")
        self.assertEqual(env["SEMBUNYIKA_RELAY"], "1234")


if __name__ == "__main__":
    unittest.main()
