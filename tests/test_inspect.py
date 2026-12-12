"""https inspection with a real (in-process) mitmproxy, all on 127.0.0.1."""

import asyncio
import shutil
import ssl
import tempfile
import unittest
from pathlib import Path

from sembunyika import inspect_tls, relay, upstream
from sembunyika.feed import Proxy
from sembunyika.upstream import Upstream

from .fakes import IpServer, Socks5Proxy


class Ca(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_ca_created_once(self):
        ca = inspect_tls.ensure_ca(self.dir)
        first = ca.read_bytes()
        inspect_tls.ensure_ca(self.dir)
        self.assertEqual(ca.read_bytes(), first)
        self.assertEqual(oct(self.dir.stat().st_mode & 0o777), "0o700")

    def test_flags_and_env(self):
        ca = inspect_tls.ensure_ca(self.dir)
        flag = inspect_tls.chromium_flags(ca)[0]
        self.assertTrue(flag.startswith("--ignore-certificate-errors-spki-list="))
        self.assertEqual(len(flag.split("=", 1)[1]), 44)  # base64 of 32 bytes
        env = inspect_tls.tool_env(ca)
        self.assertEqual(env["NODE_EXTRA_CA_CERTS"], str(ca))
        bundle = Path(env["SSL_CERT_FILE"])
        self.assertTrue(bundle.read_bytes().endswith(ca.read_bytes()))
        self.assertTrue(str(bundle).startswith(str(self.dir)))  # never system-wide

    def test_firefox_needs_certutil(self):
        with self.assertRaisesRegex(inspect_tls.InspectError, "libnss3-tools"):
            inspect_tls.firefox_trust(self.dir, self.dir / "ca.pem", which=lambda c: None)


class Live(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.ip = await IpServer("198.51.100.9").start()
        self.proxy = await Socks5Proxy().start()
        self.relay = relay.Relay(connect_timeout=5)
        self.ins = inspect_tls.make_inspector(self.relay, self.dir)

    async def asyncTearDown(self):
        await self.ins.stop()
        await self.relay.stop()
        await self.ip.stop()
        await self.proxy.stop()
        shutil.rmtree(self.dir, ignore_errors=True)

    async def test_plain_http_request_is_logged_and_goes_through_proxy(self):
        route = await self.relay.add("app", Proxy("socks5", "127.0.0.1", self.proxy.port))
        await inspect_tls.attach(self.relay, self.ins, route)
        r = await upstream.http_get(f"http://127.0.0.1:{self.ip.port}/hello", 10,
                                    via=Upstream("socks5", "127.0.0.1", route.port))
        self.assertEqual(r.text(), "198.51.100.9")
        await asyncio.sleep(0.3)
        reqs = [c for c in route.conns if c.request]
        self.assertEqual(reqs[0].request, f"GET http://127.0.0.1:{self.ip.port}/hello")
        self.assertTrue(reqs[0].status.startswith("200"))
        self.assertIn(("127.0.0.1", self.ip.port), [x for x in self.proxy.seen if isinstance(x, tuple)])

    def test_refused_certificate_reporting(self):
        """tls 1.3: handshake done on our side, then the client leaves without a request."""
        from types import SimpleNamespace as NS

        refused = []
        ins = inspect_tls.Inspector(self.dir, on_request=lambda *a: None, on_refused=lambda *a: refused.append(a))
        rep = inspect_tls._Reporter(ins)
        client = NS(id="c1", sni="pinned.example", proxy_mode=NS(full_spec="x"))
        ins.modes["x"] = "route"
        rep.tls_established_client(NS(context=NS(client=client)))
        rep.client_disconnected(client)
        self.assertEqual(refused[0][:2], ("route", "pinned.example"))
        # a client that sends a request is fine
        client2 = NS(id="c2", sni="ok.example", proxy_mode=NS(full_spec="x"))
        rep.tls_established_client(NS(context=NS(client=client2)))
        rep.requestheaders(NS(client_conn=client2))
        rep.client_disconnected(client2)
        self.assertEqual(len(refused), 1)

if __name__ == "__main__":
    unittest.main()
