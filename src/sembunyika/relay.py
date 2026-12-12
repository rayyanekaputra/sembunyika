"""the local relay: a socks5 server on 127.0.0.1 that sends each connection
through the proxy assigned to the app, and records it for the live log.

every launched app gets its own listening port on the relay. that's how the
relay knows which app a connection belongs to (browsers can't send a socks
username to tell us), and so which proxy to use.

server side of rfc 1928: greeting → we pick "no auth" → connect request →
reply → then bytes are piped both ways untouched.
"""

from __future__ import annotations

import asyncio
import contextlib
import itertools
import struct
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from . import upstream
from .feed import Proxy

CONNECT_TIMEOUT = 15.0
# force mode's namespace asks dns over tcp at this address (see netns.py).
# the relay answers those queries itself with dns-over-https (rfc 8484)
# through the app's proxy: port 443 works through nearly every proxy, while
# many http proxies refuse CONNECT to port 53.
DOH_URL = "https://1.1.1.1/dns-query"
# this many proxy failures in a row make the relay re-test the proxy
SUSPECT_AFTER = 3

# rfc 1928 reply codes
OK, FAILURE, REFUSED, CMD_UNSUPPORTED, ATYP_UNSUPPORTED = 0, 1, 5, 7, 8


@dataclass(eq=False)
class Conn:
    """one connection an app opened, as shown in the live log."""

    id: int
    app: str
    host: str
    port: int
    proxy: str  # proxy url used
    started: float = field(default_factory=time.time)
    ended: float | None = None
    up: int = 0  # bytes app → internet
    down: int = 0  # bytes internet → app
    status: str = "opening"  # opening, open, ok, failed: …, blocked: …
    note: str = ""  # set for log notices (proxy dead, switched) instead of a connection
    request: str = ""  # set for decrypted requests (https inspection)

    @property
    def duration(self) -> float:
        return (self.ended or time.time()) - self.started

    @property
    def target(self) -> str:
        return f"[{self.host}]:{self.port}" if ":" in self.host else f"{self.host}:{self.port}"


@dataclass(eq=False)
class Route:
    """one app's way out: its listening port and its proxy."""

    app: str
    proxy: Proxy
    port: int = 0
    conns: list[Conn] = field(default_factory=list)
    server: asyncio.base_events.Server | None = None
    tasks: set = field(default_factory=set)
    failover: bool = False  # False: kill switch (block). True: move to the next proxy
    filter: object = None  # feed.Filter used to pick a failover proxy
    dead: bool = False  # proxy found dead: new connections are blocked
    fails: int = 0  # proxy failures in a row
    checking: bool = False
    inspect_port: int = 0  # mitmproxy's port for this app, 0 = no inspection
    entry: asyncio.base_events.Server | None = None  # http CONNECT entry mitmproxy uses
    entry_port: int = 0
    dns_host: str = ""  # force mode: tcp dns to this ip:53 is answered via doh

    @property
    def active(self) -> int:
        return sum(c.ended is None for c in self.conns)


def socks5_reply(code: int) -> bytes:
    # bound address 0.0.0.0:0: clients don't need it for connect
    return bytes([5, code, 0, 1]) + b"\0\0\0\0" + struct.pack(">H", 0)


class Relay:
    """`check(proxy)` re-tests a proxy (True = alive). `pick_next(route)` returns
    the next proxy for failover, or None. `on_dead(route)` tells the ui."""

    def __init__(self, on_event: Callable[[Route, Conn], None] | None = None,
                 connect_timeout: float = CONNECT_TIMEOUT, max_log: int = 5000,
                 check: Callable[[Proxy], Awaitable[bool]] | None = None,
                 pick_next: Callable[[Route], Proxy | None] | None = None,
                 on_dead: Callable[[Route], None] | None = None) -> None:
        self.routes: list[Route] = []
        self.on_event = on_event
        self.connect_timeout = connect_timeout
        self.max_log = max_log
        self.check = check
        self.pick_next = pick_next
        self.on_dead = on_dead
        self.doh_url = DOH_URL
        self._ids = itertools.count(1)
        self._bg: set[asyncio.Task] = set()

    # ── kill switch / failover ──
    def note(self, route: Route, text: str) -> None:
        c = Conn(next(self._ids), route.app, "", 0, route.proxy.url, status="note", note=text)
        c.ended = c.started
        self.log(route, c)
        self.emit(route, c)

    def proxy_failed(self, route: Route) -> None:
        route.fails += 1
        if route.fails >= SUSPECT_AFTER and not route.checking and not route.dead:
            t = asyncio.get_running_loop().create_task(self.suspect(route))
            self._bg.add(t)
            t.add_done_callback(self._bg.discard)

    async def suspect(self, route: Route) -> None:
        """several failures in a row: is the proxy really dead?"""
        route.checking = True
        try:
            alive = await self.check(route.proxy) if self.check else False
        finally:
            route.checking = False
        if alive:
            route.fails = 0
            return
        self.proxy_dead(route)

    def proxy_dead(self, route: Route) -> None:
        dead_url = route.proxy.url
        if route.failover and self.fail_over(route):
            return
        route.dead = True
        self.note(route, f"proxy dead: {dead_url}. traffic blocked")
        if self.on_dead:
            self.on_dead(route)

    def fail_over(self, route: Route) -> bool:
        """switch to the next working proxy. returns False if there is none."""
        nxt = self.pick_next(route) if self.pick_next else None
        if nxt is None:
            self.note(route, "no other working proxy to fail over to")
            return False
        old = route.proxy.url
        route.proxy, route.dead, route.fails = nxt, False, 0
        self.note(route, f"switched {old} → {nxt.url}")
        return True

    def log(self, route: Route, conn: Conn) -> None:
        route.conns.append(conn)
        if len(route.conns) > self.max_log:
            del route.conns[: len(route.conns) - self.max_log]

    async def add(self, app: str, proxy: Proxy, port: int = 0, host: str = "127.0.0.1") -> Route:
        """start listening for one app. port 0 lets the os pick a free one.
        force mode passes its veth address as `host`."""
        route = Route(app, proxy)

        async def handle(reader, writer):
            task = asyncio.current_task()
            route.tasks.add(task)
            try:
                await self.serve(route, reader, writer)
            finally:
                route.tasks.discard(task)

        route.server = await asyncio.start_server(handle, host, port)
        route.port = route.server.sockets[0].getsockname()[1]
        self.routes.append(route)
        return route

    async def add_route(self, route: Route, port: int = 0) -> Route:
        """like add(), for a Route made by the caller (to set failover etc.)."""
        added = await self.add(route.app, route.proxy, port)
        added.failover, added.filter = route.failover, route.filter
        return added

    async def remove(self, route: Route) -> None:
        if route.server:
            route.server.close()
        if route.entry:
            route.entry.close()
        for t in list(route.tasks):
            t.cancel()
        if route.tasks:
            await asyncio.gather(*route.tasks, return_exceptions=True)
        if route in self.routes:
            self.routes.remove(route)

    async def stop(self) -> None:
        for r in list(self.routes):
            await self.remove(r)
        for t in list(self._bg):
            t.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await t

    def emit(self, route: Route, conn: Conn) -> None:
        if self.on_event:
            self.on_event(route, conn)

    async def serve(self, route: Route, reader, writer) -> None:
        conn = None
        w2 = None
        try:
            target = await self.handshake(reader, writer)
            if target is None:
                return
            host, port = target
            conn = Conn(next(self._ids), route.app, host, port, route.proxy.url)
            self.log(route, conn)
            if route.dead:
                # kill switch: never a direct connection, not even a try
                conn.status = "blocked: proxy dead"
                writer.write(socks5_reply(FAILURE))
                await writer.drain()
                return
            self.emit(route, conn)
            if route.dns_host and (host, port) == (route.dns_host, 53):
                writer.write(socks5_reply(OK))
                await writer.drain()
                conn.status = "open"
                await self.serve_dns(route, reader, writer, conn)
                conn.status = "ok" if conn.down else "failed: no dns answer"
                return
            up = route.proxy.upstream()
            if route.inspect_port:
                # hand it to mitmproxy as an http CONNECT; it comes back via route.entry
                up = upstream.Upstream("http", "127.0.0.1", route.inspect_port)
            try:
                r2, w2 = await upstream.open_via(up, host, port, self.connect_timeout)
            except upstream.ProxyError as e:
                if not (up.protocol == "http" and port == 80 and "refused connect" in str(e)):
                    conn.status = f"failed: {describe(e)}"
                    if proxy_level(e):
                        self.proxy_failed(route)
                    writer.write(socks5_reply(FAILURE))
                    await writer.drain()
                    return
                # many http proxies only allow CONNECT to 443. plain http can
                # still go through them as a classic proxy request instead.
                w2 = await self.plain_http(route, up, reader, writer, conn)
                return
            except (OSError, asyncio.TimeoutError) as e:
                # never fall back to a direct connection
                conn.status = f"failed: {describe(e)}"
                self.proxy_failed(route)
                writer.write(socks5_reply(REFUSED if isinstance(e, ConnectionRefusedError) else FAILURE))
                await writer.drain()
                return
            route.fails = 0
            writer.write(socks5_reply(OK))
            await writer.drain()
            conn.status = "open"
            self.emit(route, conn)
            await asyncio.gather(
                self.pipe(reader, w2, conn, "up"),
                self.pipe(r2, writer, conn, "down"),
            )
            conn.status = "ok"
        except (asyncio.IncompleteReadError, ConnectionError):
            if conn and conn.status in ("opening", "open"):
                conn.status = "ok" if conn.down else "failed: closed early"
        except asyncio.CancelledError:
            if conn and conn.status in ("opening", "open"):
                conn.status = "ok" if conn.down else "failed: stopped"
            raise
        finally:
            writer.close()
            if w2 is not None:
                w2.close()
            if conn:
                conn.ended = time.time()
                self.emit(route, conn)

    async def serve_dns(self, route: Route, reader, writer, conn: Conn) -> None:
        """dns over tcp (rfc 1035 §4.2.2: 2-byte length, then the message),
        each query answered by doh through the app's proxy."""
        while True:
            try:
                (n,) = struct.unpack(">H", await reader.readexactly(2))
                query = await reader.readexactly(n)
            except asyncio.IncompleteReadError:
                return
            conn.up += n + 2
            try:
                r = await upstream.http_request(
                    "POST", self.doh_url, self.connect_timeout, via=route.proxy.upstream(), body=query,
                    headers={"Content-Type": "application/dns-message", "Accept": "application/dns-message"})
            except (OSError, asyncio.TimeoutError, upstream.ProxyError) as e:
                conn.status = f"failed: dns via proxy: {describe(e)}"
                self.proxy_failed(route)
                return
            if r.status != 200 or not r.body:
                conn.status = f"failed: dns answered {r.status}"
                return
            route.fails = 0
            writer.write(struct.pack(">H", len(r.body)) + r.body)
            await writer.drain()
            conn.down += len(r.body) + 2

    # ── https inspection: the http CONNECT entry mitmproxy sends traffic back into ──
    async def add_entry(self, route: Route) -> int:
        async def handle(reader, writer):
            task = asyncio.current_task()
            route.tasks.add(task)
            try:
                await self.serve_entry(route, reader, writer)
            finally:
                route.tasks.discard(task)

        route.entry = await asyncio.start_server(handle, "127.0.0.1", 0)
        route.entry_port = route.entry.sockets[0].getsockname()[1]
        return route.entry_port

    async def serve_entry(self, route: Route, reader, writer) -> None:
        """CONNECT host:port → tunnel through the app's proxy. absolute-form
        requests (plain http) → sent through the proxy as one request."""
        w2 = None
        try:
            head = await reader.readuntil(b"\r\n\r\n")
            method, target, _ = (head.split(b"\r\n", 1)[0].decode("latin-1").split(" ") + ["", ""])[:3]
            if route.dead:
                writer.write(b"HTTP/1.1 502 proxy dead\r\n\r\n")
                return
            if method == "CONNECT":
                host, _, port = target.rpartition(":")
                host = host.strip("[]")
                up = route.proxy.upstream()
                try:
                    r2, w2 = await upstream.open_via(up, host, int(port), self.connect_timeout)
                except upstream.ProxyError as e:
                    if up.protocol == "http" and int(port) == 80 and "refused connect" in str(e):
                        # same fallback as without inspection: one absolute-url request
                        writer.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
                        await writer.drain()
                        inner = await reader.readuntil(b"\r\n\r\n")
                        auth = upstream.basic_auth(up.user, up.pwd or "") if up.user else None
                        r2, w2 = await asyncio.wait_for(asyncio.open_connection(up.host, up.port), self.connect_timeout)
                        w2.write(absolute_request(inner, host, 80, auth))
                        await asyncio.gather(self.pipe_plain(reader, w2), self.pipe_plain(r2, writer))
                        return
                    if proxy_level(e):
                        self.proxy_failed(route)
                    writer.write(b"HTTP/1.1 502 " + describe(e).encode()[:80] + b"\r\n\r\n")
                    return
                except (OSError, asyncio.TimeoutError) as e:
                    self.proxy_failed(route)
                    writer.write(b"HTTP/1.1 502 " + describe(e).encode()[:80] + b"\r\n\r\n")
                    return
                route.fails = 0
                writer.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
                await writer.drain()
                await asyncio.gather(self.pipe_plain(reader, w2), self.pipe_plain(r2, writer))
                return
            u = upstream.urlsplit(target)
            host, port = u.hostname or "", u.port or 80
            try:
                r2, w2 = await upstream.open_via(route.proxy.upstream(), host, port, self.connect_timeout)
            except (OSError, asyncio.TimeoutError, upstream.ProxyError):
                writer.write(b"HTTP/1.1 502 proxy failed\r\n\r\n")
                return
            path = (u.path or "/") + (f"?{u.query}" if u.query else "")
            lines = head.decode("latin-1").split("\r\n")
            first = f"{method} {path} {lines[0].rsplit(' ', 1)[-1]}"
            rest = [l for l in lines[1:] if l and not l.lower().startswith(("connection:", "proxy-connection:"))]
            w2.write(("\r\n".join([first, *rest, "Connection: close"]) + "\r\n\r\n").encode("latin-1"))
            await asyncio.gather(self.pipe_plain(reader, w2), self.pipe_plain(r2, writer))
        except (asyncio.IncompleteReadError, asyncio.LimitOverrunError, ConnectionError, ValueError):
            pass
        finally:
            writer.close()
            if w2 is not None:
                w2.close()

    async def pipe_plain(self, reader, writer) -> None:
        try:
            while data := await reader.read(65536):
                writer.write(data)
                await writer.drain()
        except ConnectionError:
            pass
        finally:
            try:
                if writer.can_write_eof():
                    writer.write_eof()
            except (OSError, RuntimeError):
                writer.close()

    def add_request(self, route: Route, text: str, status: str) -> None:
        c = Conn(next(self._ids), route.app, "", 0, route.proxy.url, status=status, request=text)
        c.ended = c.started
        self.log(route, c)
        self.emit(route, c)

    async def plain_http(self, route: Route, up, reader, writer, conn: Conn):
        """send one http request as an absolute-url GET through an http proxy.

        `Connection: close` makes the server end the connection after one
        response, so we never have to find where a second request starts.
        """
        writer.write(socks5_reply(OK))
        await writer.drain()
        head = await reader.readuntil(b"\r\n\r\n")
        auth = upstream.basic_auth(up.user, up.pwd or "") if up.user else None
        r2, w2 = await asyncio.wait_for(asyncio.open_connection(up.host, up.port), self.connect_timeout)
        w2.write(absolute_request(head, conn.host, conn.port, auth))
        conn.up += len(head)
        conn.status = "open"
        self.emit(route, conn)
        await asyncio.gather(self.pipe(reader, w2, conn, "up"), self.pipe(r2, writer, conn, "down"))
        conn.status = "ok"
        return w2

    async def handshake(self, reader, writer) -> tuple[str, int] | None:
        ver, n = await reader.readexactly(2)
        if ver != 5:
            return None
        methods = await reader.readexactly(n)
        if 0 not in methods:
            writer.write(b"\x05\xff")  # we only offer "no auth"
            await writer.drain()
            return None
        writer.write(b"\x05\x00")
        await writer.drain()
        ver, cmd, _, atyp = await reader.readexactly(4)
        if cmd != 1:  # only connect; bind and udp associate are not supported
            writer.write(socks5_reply(CMD_UNSUPPORTED))
            await writer.drain()
            return None
        try:
            return await upstream.read_socks5_address(reader, atyp)
        except upstream.ProxyError:
            writer.write(socks5_reply(ATYP_UNSUPPORTED))
            await writer.drain()
            return None

    async def pipe(self, reader, writer, conn: Conn, direction: str) -> None:
        try:
            while data := await reader.read(65536):
                writer.write(data)
                if direction == "up":
                    conn.up += len(data)
                else:
                    conn.down += len(data)
                await writer.drain()
        except ConnectionError:
            pass
        finally:
            # half-close: tell the other side we're done sending
            try:
                if writer.can_write_eof():
                    writer.write_eof()
                else:
                    writer.close()
            except (OSError, RuntimeError):
                writer.close()


def absolute_request(head: bytes, host: str, port: int, auth: str | None = None) -> bytes:
    """turn `GET /path HTTP/1.1` into `GET http://host/path HTTP/1.1` (rfc 9112
    §3.2.2, absolute-form), and ask for the connection to close afterwards."""
    lines = head.decode("latin-1").split("\r\n")
    method, target, version = (lines[0].split(" ", 2) + ["", ""])[:3]
    if target.startswith("/"):
        hostport = host if port == 80 else f"{host}:{port}"
        target = f"http://{hostport}{target}"
    keep = [l for l in lines[1:] if l and not l.lower().startswith(("connection:", "proxy-connection:", "proxy-authorization:"))]
    keep.append("Connection: close")
    if auth:
        keep.append(f"Proxy-Authorization: Basic {auth}")
    return ("\r\n".join([f"{method} {target} {version}", *keep]) + "\r\n\r\n").encode("latin-1")


def proxy_level(e: upstream.ProxyError) -> bool:
    """did the proxy itself break, or only refuse this one target?
    a socks "host unreachable" says the proxy works; closing on us doesn't."""
    msg = str(e)
    return not any(k in msg for k in ("unreachable", "refused connect", "not allowed", "ttl expired",
                                      "connection refused", "rejected"))


def describe(e: BaseException) -> str:
    if isinstance(e, asyncio.TimeoutError):
        return "proxy timed out"
    if isinstance(e, ConnectionRefusedError):
        return "proxy refused"
    return str(e) or type(e).__name__
