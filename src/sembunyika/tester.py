"""testing proxies: does it work, how fast, and which ip does the world see."""

from __future__ import annotations

import asyncio
import ipaddress
import time
from collections.abc import Callable

from . import upstream
from .feed import ALIVE, DEAD, TESTING, Proxy

# https on purpose: http proxies must then accept CONNECT (a tunnel), which
# many free ones refuse. those still pass a plain-http test but can't load
# any https site, so they'd be useless in a browser. the body is just the ip.
IP_URL = "https://api.ipify.org/"
REAL_IP_URL = IP_URL
TIMEOUT = 10.0
CONCURRENCY = 100


def parse_ip(body: str) -> str:
    ip = body.strip()
    ipaddress.ip_address(ip)  # raises ValueError if the body isn't an ip
    return ip


async def real_ip(timeout: float = 10) -> str:
    r = await upstream.http_get(REAL_IP_URL, timeout)
    if r.status != 200:
        raise upstream.ProxyError(f"ip service answered {r.status}")
    return parse_ip(r.text())


async def test_proxy(
    p: Proxy, real: str | None = None, timeout: float = TIMEOUT, url: str = IP_URL
) -> Proxy:
    """test one proxy in place and return it."""
    p.state = TESTING
    start = time.perf_counter()
    try:
        r = await upstream.http_get(url, timeout, via=p.upstream())
        if r.status != 200:
            raise upstream.ProxyError(f"answered {r.status}")
        p.exit_ip = parse_ip(r.text())
        p.latency_ms = (time.perf_counter() - start) * 1000
        p.leaks = real is not None and p.exit_ip == real
        p.state, p.error = ALIVE, ""
    except (OSError, asyncio.TimeoutError, ValueError, upstream.ProxyError) as e:
        p.state, p.latency_ms, p.exit_ip, p.leaks = DEAD, None, None, False
        p.error = describe(e)
    return p


def describe(e: BaseException) -> str:
    if isinstance(e, asyncio.TimeoutError):
        return "timed out"
    if isinstance(e, ConnectionRefusedError):
        return "connection refused"
    if isinstance(e, ValueError):
        return "bad answer (not an ip)"
    return str(e) or type(e).__name__


async def test_all(
    proxies: list[Proxy],
    real: str | None = None,
    on_result: Callable[[Proxy], None] | None = None,
    concurrency: int = CONCURRENCY,
    timeout: float = TIMEOUT,
    url: str = IP_URL,
) -> None:
    """test many proxies, at most `concurrency` at once.

    a semaphore is a counter of free slots: each test waits for a slot,
    so we never open more than `concurrency` sockets at the same time.
    """
    slots = asyncio.Semaphore(concurrency)

    async def one(p: Proxy) -> None:
        async with slots:
            await test_proxy(p, real, timeout, url)
        if on_result:
            on_result(p)

    await asyncio.gather(*(one(p) for p in proxies))
