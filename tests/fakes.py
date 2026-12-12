"""small fake servers on 127.0.0.1 so tests never touch the internet."""

from __future__ import annotations

import asyncio
import struct

from sembunyika import upstream


async def pipe(reader, writer):
    try:
        while data := await reader.read(65536):
            writer.write(data)
            await writer.drain()
    except (ConnectionError, asyncio.CancelledError):
        pass
    finally:
        writer.close()


class Server:
    """base: start() listens on a free port, stop() closes everything."""

    def __init__(self):
        self.server = None
        self.port = 0
        self.seen: list = []

    async def start(self):
        self.server = await asyncio.start_server(self.handle, "127.0.0.1", 0)
        self.port = self.server.sockets[0].getsockname()[1]
        return self

    async def stop(self):
        self.server.close()
        await self.server.wait_closed()

    async def handle(self, reader, writer):
        raise NotImplementedError


class IpServer(Server):
    """answers every GET with `body`, optionally chunked."""

    def __init__(self, body="203.0.113.7", chunked=False, status=200):
        super().__init__()
        self.body, self.chunked, self.status = body, chunked, status

    async def handle(self, reader, writer):
        head = await reader.readuntil(b"\r\n\r\n")
        self.seen.append(head)
        body = self.body.encode()
        if self.chunked:
            half = len(body) // 2
            payload = b"".join(
                f"{len(part):x}\r\n".encode() + part + b"\r\n" for part in (body[:half], body[half:]) if part
            ) + b"0\r\n\r\n"
            extra = "Transfer-Encoding: chunked"
        else:
            payload = body
            extra = f"Content-Length: {len(body)}"
        writer.write(f"HTTP/1.1 {self.status} X\r\n{extra}\r\nConnection: close\r\n\r\n".encode() + payload)
        await writer.drain()
        writer.close()


class Socks5Proxy(Server):
    """a real (tiny) socks5 proxy. with `login`, requires rfc 1929 auth."""

    def __init__(self, login=None, reply=0, hosts=None):
        super().__init__()
        self.login, self.reply = login, reply
        self.hosts = hosts or {}  # name → address, like the proxy's own dns

    async def handle(self, reader, writer):
        try:
            ver, n = await reader.readexactly(2)
            methods = await reader.readexactly(n)
            self.seen.append(bytes([ver, n]) + methods)
            if self.login:
                if 2 not in methods:
                    writer.write(b"\x05\xff")
                    return
                writer.write(b"\x05\x02")
                await writer.drain()
                _, ulen = await reader.readexactly(2)
                user = (await reader.readexactly(ulen)).decode()
                plen = (await reader.readexactly(1))[0]
                pwd = (await reader.readexactly(plen)).decode()
                ok = (user, pwd) == self.login
                writer.write(b"\x01" + (b"\x00" if ok else b"\x01"))
                if not ok:
                    return
            else:
                writer.write(b"\x05\x00")
            await writer.drain()
            req = await reader.readexactly(4)
            host, port = await upstream.read_socks5_address(reader, req[3])
            self.seen.append((host, port))
            if self.reply:
                writer.write(bytes([5, self.reply, 0, 1]) + b"\0" * 6)
                return
            r2, w2 = await asyncio.open_connection(self.hosts.get(host, host), port)
            writer.write(b"\x05\x00\x00\x01\x7f\x00\x00\x01" + struct.pack(">H", 1))
            await writer.drain()
            await asyncio.gather(pipe(reader, w2), pipe(r2, writer))
        finally:
            writer.close()


class Socks4Proxy(Server):
    def __init__(self, accept=True):
        super().__init__()
        self.accept = accept

    async def handle(self, reader, writer):
        try:
            head = await reader.readexactly(8)
            (port,) = struct.unpack(">H", head[2:4])
            await reader.readuntil(b"\x00")  # user id
            if head[4:7] == b"\0\0\0" and head[7]:
                host = (await reader.readuntil(b"\x00"))[:-1].decode()
            else:
                host = ".".join(map(str, head[4:8]))
            self.seen.append((host, port))
            if not self.accept:
                writer.write(b"\x00\x5b" + b"\0" * 6)
                return
            r2, w2 = await asyncio.open_connection(host, port)
            writer.write(b"\x00\x5a" + b"\0" * 6)
            await writer.drain()
            await asyncio.gather(pipe(reader, w2), pipe(r2, writer))
        finally:
            writer.close()


class HttpProxy(Server):
    """handles absolute-url GET (forwarded) and CONNECT (tunnel).
    with `connect_ports`, CONNECT is refused (403) to any other port."""

    def __init__(self, connect_ports=None):
        super().__init__()
        self.connect_ports = connect_ports

    async def handle(self, reader, writer):
        try:
            head = await reader.readuntil(b"\r\n\r\n")
            self.seen.append(head)
            method, target, _ = head.split(b"\r\n")[0].decode().split(" ")
            if method == "CONNECT":
                host, port = target.rsplit(":", 1)
                if self.connect_ports is not None and int(port) not in self.connect_ports:
                    writer.write(b"HTTP/1.1 403 Forbidden\r\n\r\n")
                    return
                r2, w2 = await asyncio.open_connection(host, int(port))
                writer.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
                await writer.drain()
                await asyncio.gather(pipe(reader, w2), pipe(r2, writer))
                return
            u = upstream.urlsplit(target)
            r2, w2 = await asyncio.open_connection(u.hostname, u.port or 80)
            w2.write(head.replace(target.encode(), (u.path or "/").encode(), 1))
            await w2.drain()
            await pipe(r2, writer)
        finally:
            writer.close()


class DeadPort:
    """a port with nothing listening (bind, read the port, close)."""

    @staticmethod
    async def get() -> int:
        s = await asyncio.start_server(lambda r, w: None, "127.0.0.1", 0)
        port = s.sockets[0].getsockname()[1]
        s.close()
        await s.wait_closed()
        return port
