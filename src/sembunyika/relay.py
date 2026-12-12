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
import itertools
import struct
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from . import upstream
from .feed import Proxy

CONNECT_TIMEOUT = 15.0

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

    @property
    def active(self) -> int:
        return sum(c.ended is None for c in self.conns)


def socks5_reply(code: int) -> bytes:
    # bound address 0.0.0.0:0: clients don't need it for connect
    return bytes([5, code, 0, 1]) + b"\0\0\0\0" + struct.pack(">H", 0)


class Relay:
    def __init__(self, on_event: Callable[[Route, Conn], None] | None = None,
                 connect_timeout: float = CONNECT_TIMEOUT, max_log: int = 5000) -> None:
        self.routes: list[Route] = []
        self.on_event = on_event
        self.connect_timeout = connect_timeout
        self.max_log = max_log
        self._ids = itertools.count(1)

    async def add(self, app: str, proxy: Proxy, port: int = 0) -> Route:
        """start listening for one app. port 0 lets the os pick a free one."""
        route = Route(app, proxy)

        async def handle(reader, writer):
            task = asyncio.current_task()
            route.tasks.add(task)
            try:
                await self.serve(route, reader, writer)
            finally:
                route.tasks.discard(task)

        route.server = await asyncio.start_server(handle, "127.0.0.1", port)
        route.port = route.server.sockets[0].getsockname()[1]
        self.routes.append(route)
        return route

    async def remove(self, route: Route) -> None:
        if route.server:
            route.server.close()
        for t in list(route.tasks):
            t.cancel()
        if route.tasks:
            await asyncio.gather(*route.tasks, return_exceptions=True)
        if route in self.routes:
            self.routes.remove(route)

    async def stop(self) -> None:
        for r in list(self.routes):
            await self.remove(r)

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
            route.conns.append(conn)
            if len(route.conns) > self.max_log:
                del route.conns[: len(route.conns) - self.max_log]
            self.emit(route, conn)
            try:
                r2, w2 = await upstream.open_via(route.proxy.upstream(), host, port, self.connect_timeout)
            except (OSError, asyncio.TimeoutError, upstream.ProxyError) as e:
                # never fall back to a direct connection
                conn.status = f"failed: {describe(e)}"
                writer.write(socks5_reply(REFUSED if isinstance(e, ConnectionRefusedError) else FAILURE))
                await writer.drain()
                return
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


def describe(e: BaseException) -> str:
    if isinstance(e, asyncio.TimeoutError):
        return "proxy timed out"
    if isinstance(e, ConnectionRefusedError):
        return "proxy refused"
    return str(e) or type(e).__name__
