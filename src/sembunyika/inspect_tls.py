"""https inspection (opt-in, per app), burp-style, using mitmproxy.

path of an inspected app's connection:

    app ─socks5─▶ relay ─CONNECT─▶ mitmproxy ─CONNECT─▶ relay "entry" ─▶ app's proxy ─▶ site
                         (decrypts with our ca)     (http CONNECT server)

so the proxy, the kill switch and the connection log work exactly as without
inspection; mitmproxy only sits in the middle and reports each request.

- our ca lives in ~/.local/share/sembunyika/ (mitmproxy's confdir) and is
  never installed system-wide.
- browsers get it through their temporary profile: chromium with
  --ignore-certificate-errors-spki-list (trust exactly our key), firefox
  with certutil into the profile's cert db. cli tools get SSL_CERT_FILE /
  REQUESTS_CA_BUNDLE / NODE_EXTRA_CA_CERTS / CURL_CA_BUNDLE.
- apps that pin certificates refuse our certificate: that shows up as a
  "client refused our certificate" row, never hidden.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import os
import shutil
import socket
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

CA_NAME = "mitmproxy-ca-cert.pem"  # mitmproxy's own file names in its confdir


def ca_dir(home: str | None = None) -> Path:
    return Path(home or os.path.expanduser("~")) / ".local" / "share" / "sembunyika"


def ensure_ca(confdir: Path) -> Path:
    """create our ca once (mitmproxy's CertStore makes it if missing)."""
    from mitmproxy.certs import CertStore

    confdir.mkdir(parents=True, exist_ok=True)
    os.chmod(confdir, 0o700)
    CertStore.from_store(str(confdir), "mitmproxy", 2048)
    return confdir / CA_NAME


def spki_hash(ca_pem: Path) -> str:
    """base64(sha256(subjectPublicKeyInfo)): what chromium's spki list wants."""
    from cryptography import x509
    from cryptography.hazmat.primitives import serialization

    cert = x509.load_pem_x509_certificate(ca_pem.read_bytes())
    spki = cert.public_key().public_bytes(serialization.Encoding.DER,
                                          serialization.PublicFormat.SubjectPublicKeyInfo)
    return base64.b64encode(hashlib.sha256(spki).digest()).decode()


def ca_bundle(ca_pem: Path) -> Path:
    """system roots + our ca, for tools whose env var replaces the trust store."""
    out = ca_pem.parent / "bundle-with-sembunyika-ca.pem"
    system = Path("/etc/ssl/certs/ca-certificates.crt")
    data = (system.read_bytes() if system.exists() else b"") + b"\n" + ca_pem.read_bytes()
    out.write_bytes(data)
    return out


def tool_env(ca_pem: Path) -> dict[str, str]:
    bundle = str(ca_bundle(ca_pem))
    return {
        "SSL_CERT_FILE": bundle,
        "REQUESTS_CA_BUNDLE": bundle,
        "CURL_CA_BUNDLE": bundle,
        "NODE_EXTRA_CA_CERTS": str(ca_pem),
    }


def chromium_flags(ca_pem: Path) -> list[str]:
    return [f"--ignore-certificate-errors-spki-list={spki_hash(ca_pem)}"]


class InspectError(RuntimeError):
    pass


def firefox_trust(profile: Path, ca_pem: Path, which=shutil.which) -> None:
    certutil = which("certutil")
    if not certutil:
        raise InspectError("inspecting firefox needs certutil to trust our ca in its temporary profile: "
                           "sudo apt install libnss3-tools")
    for cmd in (
        [certutil, "-N", "-d", f"sql:{profile}", "--empty-password"],
        [certutil, "-A", "-d", f"sql:{profile}", "-n", "sembunyika", "-t", "C,,", "-i", str(ca_pem)],
    ):
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode != 0:
            raise InspectError(f"certutil failed: {r.stderr.strip()}")


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@dataclass
class Seen:
    """one decrypted request, for the live log."""

    method: str
    url: str
    status: int | None
    size: int
    error: str = ""


class Inspector:
    """one in-process mitmproxy with one listening mode per inspected app."""

    def __init__(self, confdir: Path, on_request: Callable[[str, Seen], None],
                 on_refused: Callable[[str, str, str], None]) -> None:
        self.confdir = confdir
        self.on_request = on_request
        self.on_refused = on_refused  # (app, host, reason)
        self.modes: dict[str, object] = {}  # mode spec → whatever key add() got (a relay Route)
        self.master = None
        self.task: asyncio.Task | None = None

    def spec(self, entry_port: int, listen_port: int) -> str:
        return f"upstream:http://127.0.0.1:{entry_port}@{listen_port}"

    async def add(self, app, entry_port: int) -> int:
        """start inspecting for one app; returns the port the relay sends its traffic to."""
        listen = free_port()
        spec = self.spec(entry_port, listen)
        self.modes[spec] = app
        if self.master is None:
            await self.start()
        else:
            self.master.options.update(mode=list(self.modes))
        await self.wait_listening(listen)
        return listen

    async def remove(self, entry_port: int) -> None:
        for spec in [s for s in self.modes if s.startswith(f"upstream:http://127.0.0.1:{entry_port}@")]:
            del self.modes[spec]
        if self.master is not None and self.modes:
            self.master.options.update(mode=list(self.modes))

    async def start(self) -> None:
        from mitmproxy import options
        from mitmproxy.tools.dump import DumpMaster

        ensure_ca(self.confdir)
        opts = options.Options(mode=list(self.modes), listen_host="127.0.0.1", confdir=str(self.confdir))
        self.master = DumpMaster(opts, with_termlog=False, with_dumper=False)
        self.master.addons.add(_Reporter(self))
        self.task = asyncio.get_running_loop().create_task(self.master.run())

    async def wait_listening(self, port: int, timeout: float = 10) -> None:
        loop = asyncio.get_running_loop()
        end = loop.time() + timeout
        while loop.time() < end:
            if self.task is not None and self.task.done():
                exc = self.task.exception()
                raise InspectError(f"mitmproxy stopped: {exc}")
            try:
                _, w = await asyncio.open_connection("127.0.0.1", port)
                w.close()
                return
            except OSError:
                await asyncio.sleep(0.1)
        raise InspectError("mitmproxy didn't start listening")

    def app_for(self, flow_or_data) -> str:
        conn = getattr(flow_or_data, "client_conn", None) or getattr(flow_or_data, "context", None)
        conn = getattr(conn, "client", conn)
        mode = getattr(conn, "proxy_mode", None)
        return self.modes.get(getattr(mode, "full_spec", ""))

    async def stop(self) -> None:
        if self.master is not None:
            self.master.shutdown()
            if self.task is not None:
                try:
                    await asyncio.wait_for(self.task, 5)
                except (asyncio.TimeoutError, asyncio.CancelledError, Exception):  # noqa: BLE001
                    pass
            self.master = None


class _Reporter:
    """mitmproxy addon: hands each finished request to the ui.

    refused certificates: with tls 1.2 the client's rejection fails the
    handshake (tls_failed_client). with tls 1.3 our side of the handshake is
    already done when the client checks our certificate, so it just sends an
    alert and leaves. we catch that as "tls finished, no request, gone"
    (checked for real with curl and a ca bundle without our ca).
    """

    def __init__(self, inspector: Inspector) -> None:
        self.i = inspector
        self.pending: dict[str, tuple[str, str]] = {}  # client id → (app, host)

    def tls_established_client(self, data) -> None:
        c = data.context.client
        self.pending[c.id] = (self.i.app_for(data), c.sni or "?")

    def requestheaders(self, flow) -> None:
        self.pending.pop(flow.client_conn.id, None)

    def client_disconnected(self, client) -> None:
        seen = self.pending.pop(client.id, None)
        if seen:
            self.i.on_refused(seen[0], seen[1], "the app refused our certificate (pinned, or our ca isn't trusted)")

    def response(self, flow) -> None:
        r = flow.response
        self.i.on_request(self.i.app_for(flow), Seen(
            flow.request.method, flow.request.pretty_url, r.status_code if r else None,
            len(r.raw_content or b"") if r else 0))

    def error(self, flow) -> None:
        self.i.on_request(self.i.app_for(flow), Seen(
            flow.request.method, flow.request.pretty_url, None, 0, str(flow.error)))

    def tls_failed_client(self, data) -> None:
        c = data.context.client
        self.pending.pop(c.id, None)
        self.i.on_refused(self.i.app_for(data), c.sni or "?",
                          "the app refused our certificate (pinned, or our ca isn't trusted)")


def describe_seen(s: Seen) -> tuple[str, str]:
    """(text, status) for a live-log row."""
    if s.error:
        return f"{s.method} {s.url}", f"failed: {s.error}"
    return f"{s.method} {s.url}", f"{s.status} · {s.size} B"


async def attach(relay, inspector: Inspector, route) -> None:
    """turn on inspection for one relay route."""
    route.inspect_port = await inspector.add(route, await relay.add_entry(route))


def make_inspector(relay, confdir: Path | None = None) -> Inspector:
    """an Inspector whose findings go into each route's live log."""

    def on_request(route, s: Seen) -> None:
        if route is not None:
            relay.add_request(route, *describe_seen(s))

    def on_refused(route, host: str, why: str) -> None:
        if route is not None:
            relay.add_request(route, f"tls {host}", f"refused: {why}")

    return Inspector(confdir or ca_dir(), on_request, on_refused)
