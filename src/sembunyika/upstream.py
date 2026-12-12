"""connecting through http / socks4 / socks5 proxies, plus a tiny http client.

everything here is asyncio: `await` hands control back to the event loop while
a socket waits, so hundreds of connections can be in flight on one thread.

references:
- socks5: rfc 1928, username/password auth: rfc 1929
- socks4a: the "socks 4a" extension of socks4 (proxy resolves the hostname)
- http: rfc 9112 (message syntax, chunked transfer coding)
"""

from __future__ import annotations

import asyncio
import base64
import ipaddress
import ssl
import struct
from dataclasses import dataclass
from urllib.parse import urlsplit


class ProxyError(ConnectionError):
    """the proxy refused, broke the protocol or closed early."""


# ── socks5 (rfc 1928 / 1929) ──────────────────────────────────────────────

SOCKS5_ERRORS = {
    1: "general failure",
    2: "not allowed by ruleset",
    3: "network unreachable",
    4: "host unreachable",
    5: "connection refused",
    6: "ttl expired",
    7: "command not supported",
    8: "address type not supported",
}


def socks5_greeting(with_auth: bool) -> bytes:
    # ver 5, n methods, methods: 0x00 no auth, 0x02 username/password
    methods = b"\x00\x02" if with_auth else b"\x00"
    return b"\x05" + bytes([len(methods)]) + methods


def socks5_auth(user: str, pwd: str) -> bytes:
    u, p = user.encode(), pwd.encode()
    if len(u) > 255 or len(p) > 255:
        raise ValueError("socks5 username and password must be at most 255 bytes")
    return b"\x01" + bytes([len(u)]) + u + bytes([len(p)]) + p


def socks5_address(host: str, port: int) -> bytes:
    """atyp + address + port. hostnames go as atyp 3 so the proxy resolves them."""
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        name = host.encode("idna")
        if len(name) > 255:
            raise ValueError("hostname too long for socks5")
        return b"\x03" + bytes([len(name)]) + name + struct.pack(">H", port)
    if ip.version == 4:
        return b"\x01" + ip.packed + struct.pack(">H", port)
    return b"\x04" + ip.packed + struct.pack(">H", port)


def socks5_connect(host: str, port: int) -> bytes:
    # ver 5, cmd 1 connect, reserved 0, then the address
    return b"\x05\x01\x00" + socks5_address(host, port)


async def read_socks5_address(reader: asyncio.StreamReader, atyp: int) -> tuple[str, int]:
    if atyp == 1:
        host = str(ipaddress.IPv4Address(await reader.readexactly(4)))
    elif atyp == 4:
        host = str(ipaddress.IPv6Address(await reader.readexactly(16)))
    elif atyp == 3:
        n = (await reader.readexactly(1))[0]
        host = (await reader.readexactly(n)).decode("idna")
    else:
        raise ProxyError(f"socks5: unknown address type {atyp}")
    (port,) = struct.unpack(">H", await reader.readexactly(2))
    return host, port


async def socks5_handshake(reader, writer, host, port, user=None, pwd=None) -> None:
    writer.write(socks5_greeting(bool(user)))
    await writer.drain()
    ver, method = await reader.readexactly(2)
    if ver != 5:
        raise ProxyError("not a socks5 proxy")
    if method == 0x02:
        if not user:
            raise ProxyError("socks5 proxy wants a username and password")
        writer.write(socks5_auth(user, pwd or ""))
        await writer.drain()
        if (await reader.readexactly(2))[1] != 0:
            raise ProxyError("socks5 login failed")
    elif method == 0xFF:
        raise ProxyError("socks5: no acceptable login method")
    elif method != 0x00:
        raise ProxyError(f"socks5: unexpected method {method}")
    writer.write(socks5_connect(host, port))
    await writer.drain()
    ver, rep, _, atyp = await reader.readexactly(4)
    if ver != 5:
        raise ProxyError("socks5: bad reply")
    if rep != 0:
        raise ProxyError(f"socks5: {SOCKS5_ERRORS.get(rep, f'error {rep}')}")
    await read_socks5_address(reader, atyp)  # bound address, unused


# ── socks4a ───────────────────────────────────────────────────────────────


def socks4a_connect(host: str, port: int, user: str = "") -> bytes:
    """socks4 with a real ipv4, socks4a (ip 0.0.0.x + hostname) otherwise."""
    try:
        ip = ipaddress.IPv4Address(host)
        return b"\x04\x01" + struct.pack(">H", port) + ip.packed + user.encode() + b"\x00"
    except ValueError:
        return (
            b"\x04\x01" + struct.pack(">H", port) + b"\x00\x00\x00\x01"
            + user.encode() + b"\x00" + host.encode("idna") + b"\x00"
        )


async def socks4_handshake(reader, writer, host, port, user=None) -> None:
    writer.write(socks4a_connect(host, port, user or ""))
    await writer.drain()
    reply = await reader.readexactly(8)
    if reply[1] != 0x5A:
        raise ProxyError(f"socks4: request rejected (code {reply[1]})")


# ── http ──────────────────────────────────────────────────────────────────


def basic_auth(user: str, pwd: str) -> str:
    return base64.b64encode(f"{user}:{pwd}".encode()).decode()


def http_connect_request(host: str, port: int, user=None, pwd=None) -> bytes:
    target = f"[{host}]:{port}" if ":" in host else f"{host}:{port}"
    req = f"CONNECT {target} HTTP/1.1\r\nHost: {target}\r\n"
    if user:
        req += f"Proxy-Authorization: Basic {basic_auth(user, pwd or '')}\r\n"
    return (req + "\r\n").encode()


async def http_connect_handshake(reader, writer, host, port, user=None, pwd=None) -> None:
    writer.write(http_connect_request(host, port, user, pwd))
    await writer.drain()
    status, _ = await read_head(reader)
    if status != 200:
        raise ProxyError(f"http proxy refused connect ({status})")


# ── one proxy ─────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Upstream:
    """where to connect: a proxy's protocol, host, port and optional login."""

    protocol: str  # http, socks4, socks5
    host: str
    port: int
    user: str | None = None
    pwd: str | None = None

    @classmethod
    def parse(cls, url: str) -> Upstream:
        u = urlsplit(url if "://" in url else "http://" + url)
        protocol = {"socks5h": "socks5", "socks4a": "socks4", "https": "http"}.get(
            u.scheme.lower(), u.scheme.lower()
        )
        if protocol not in ("http", "socks4", "socks5"):
            raise ValueError(f"unsupported protocol {u.scheme!r}")
        if not u.hostname or not u.port:
            raise ValueError(f"missing ip or port in {url!r}")
        return cls(protocol, u.hostname, u.port, u.username, u.password)


async def open_via(up: Upstream, host: str, port: int, timeout: float):
    """open a tcp tunnel to host:port through `up`. returns (reader, writer).

    for http proxies this uses CONNECT, which many free http proxies only
    allow to port 443. the tester uses plain GET through http proxies instead.
    """

    async def go():
        reader, writer = await asyncio.open_connection(up.host, up.port)
        try:
            if up.protocol == "socks5":
                await socks5_handshake(reader, writer, host, port, up.user, up.pwd)
            elif up.protocol == "socks4":
                await socks4_handshake(reader, writer, host, port, up.user)
            else:
                await http_connect_handshake(reader, writer, host, port, up.user, up.pwd)
        except BaseException:
            writer.close()
            raise
        return reader, writer

    try:
        return await asyncio.wait_for(go(), timeout)
    except asyncio.IncompleteReadError:
        raise ProxyError("proxy closed the connection") from None


async def close(writer: asyncio.StreamWriter) -> None:
    writer.close()
    try:
        await writer.wait_closed()
    except (OSError, ssl.SSLError):
        pass


# ── tiny http/1.1 client ──────────────────────────────────────────────────

MAX_HEAD = 64 * 1024
MAX_BODY = 8 * 1024 * 1024


async def read_head(reader: asyncio.StreamReader) -> tuple[int, dict[str, str]]:
    """status code and lowercased headers of one http response."""
    try:
        raw = await reader.readuntil(b"\r\n\r\n")
    except asyncio.LimitOverrunError:
        raise ProxyError("response head too large") from None
    except asyncio.IncompleteReadError:
        raise ProxyError("connection closed before a response") from None
    if len(raw) > MAX_HEAD:
        raise ProxyError("response head too large")
    lines = raw.decode("latin-1").split("\r\n")
    parts = lines[0].split(" ", 2)
    if len(parts) < 2 or not parts[0].startswith("HTTP/") or not parts[1].isdigit():
        raise ProxyError(f"not an http response: {lines[0][:60]!r}")
    headers = {}
    for line in lines[1:]:
        if ":" in line:
            k, v = line.split(":", 1)
            headers[k.strip().lower()] = v.strip()
    return int(parts[1]), headers


def decode_chunked(data: bytes) -> bytes:
    """decode a complete `Transfer-Encoding: chunked` body (rfc 9112 §7.1)."""
    out = bytearray()
    pos = 0
    while True:
        end = data.find(b"\r\n", pos)
        if end < 0:
            raise ProxyError("broken chunked body")
        size_field = data[pos:end].split(b";", 1)[0].strip()
        try:
            size = int(size_field, 16)
        except ValueError:
            raise ProxyError("broken chunked body") from None
        if size == 0:
            return bytes(out)
        start = end + 2
        if start + size > len(data):
            raise ProxyError("chunked body cut short")
        out += data[start : start + size]
        pos = start + size + 2  # skip the chunk's trailing crlf


async def read_body(reader: asyncio.StreamReader, headers: dict[str, str]) -> bytes:
    if "chunked" in headers.get("transfer-encoding", "").lower():
        # read until the last (size 0) chunk has arrived, or the server closes
        data = bytearray()
        while (body := decode_safe(data)) is None:
            chunk = await reader.read(65536)
            if not chunk:
                return decode_chunked(bytes(data))  # raises: cut short
            data += chunk
            if len(data) > MAX_BODY:
                raise ProxyError("response too large")
        return body
    if "content-length" in headers:
        n = int(headers["content-length"])
        if n > MAX_BODY:
            raise ProxyError("response too large")
        try:
            return await reader.readexactly(n)
        except asyncio.IncompleteReadError:
            raise ProxyError("response cut short") from None
    data = bytearray()
    while chunk := await reader.read(65536):
        data += chunk
        if len(data) > MAX_BODY:
            raise ProxyError("response too large")
    return bytes(data)


def decode_safe(data: bytes) -> bytes | None:
    try:
        return decode_chunked(bytes(data))
    except ProxyError:
        return None


@dataclass
class Response:
    status: int
    headers: dict[str, str]
    body: bytes

    def text(self) -> str:
        return self.body.decode("utf-8", errors="replace")


async def http_get(url: str, timeout: float = 15, via: Upstream | None = None) -> Response:
    return await http_request("GET", url, timeout, via)


async def http_request(method: str, url: str, timeout: float = 15, via: Upstream | None = None,
                       body: bytes = b"", headers: dict[str, str] | None = None) -> Response:
    """one http request, directly or through a proxy.

    through an http proxy, plain http urls are sent as an absolute-url GET
    (the classic proxy request) and https urls go through CONNECT.
    """
    u = urlsplit(url)
    secure = u.scheme == "https"
    host = u.hostname or ""
    port = u.port or (443 if secure else 80)
    path = (u.path or "/") + (f"?{u.query}" if u.query else "")
    req_headers = dict(headers or {})
    req_body = body

    async def go() -> Response:
        absolute = via is not None and via.protocol == "http" and not secure
        if via is None:
            reader, writer = await asyncio.open_connection(
                host, port, ssl=ssl.create_default_context() if secure else None,
                server_hostname=host if secure else None,
            )
        elif absolute:
            reader, writer = await asyncio.open_connection(via.host, via.port)
        else:
            reader, writer = await open_via(via, host, port, timeout)
            if secure:
                await writer.start_tls(ssl.create_default_context(), server_hostname=host)
        try:
            target = url if absolute else path
            req = (
                f"{method} {target} HTTP/1.1\r\nHost: {u.netloc.rsplit('@', 1)[-1]}\r\n"
                "User-Agent: sembunyika\r\nConnection: close\r\n"
            )
            extra = {"Accept": "*/*", **req_headers}
            if req_body or method == "POST":
                extra["Content-Length"] = str(len(req_body))
            req += "".join(f"{k}: {v}\r\n" for k, v in extra.items())
            if absolute and via.user:
                req += f"Proxy-Authorization: Basic {basic_auth(via.user, via.pwd or '')}\r\n"
            writer.write((req + "\r\n").encode() + req_body)
            await writer.drain()
            status, headers = await read_head(reader)
            body = await read_body(reader, headers)
            return Response(status, headers, body)
        finally:
            await close(writer)

    return await asyncio.wait_for(go(), timeout)
