"""endpoints, fetching, the proxy list, filters and ranking."""

from __future__ import annotations

import json
from dataclasses import dataclass, field

from . import upstream

PROTOCOLS = ("http", "socks4", "socks5")

# proxyscrape's free list. format=json carries country codes (ip_data.countryCode);
# format=text is one protocol://ip:port per line. both checked 2026-12-12.
PROXYSCRAPE = (
    "https://api.proxyscrape.com/v4/free-proxy-list/get"
    "?request=display_proxies&proxy_format=protocolipport&format=json"
)
PROXYSCRAPE_HOST = "api.proxyscrape.com"

# test states
UNKNOWN, TESTING, ALIVE, DEAD = "unknown", "testing", "alive", "dead"


@dataclass(eq=False)
class Proxy:
    protocol: str
    host: str
    port: int
    country: str = ""  # two-letter code, lowercase, "" if unknown
    user: str | None = None
    pwd: str | None = None
    # filled in by the tester
    state: str = UNKNOWN
    latency_ms: float | None = None
    exit_ip: str | None = None
    leaks: bool = False  # exit ip == the user's real ip
    error: str = ""
    extra: dict = field(default_factory=dict)

    @property
    def key(self) -> tuple[str, str, int]:
        return (self.protocol, self.host, self.port)

    @property
    def address(self) -> str:
        host = f"[{self.host}]" if ":" in self.host else self.host
        return f"{host}:{self.port}"

    @property
    def url(self) -> str:
        return f"{self.protocol}://{self.address}"

    def upstream(self) -> upstream.Upstream:
        return upstream.Upstream(self.protocol, self.host, self.port, self.user, self.pwd)


def parse_line(line: str, default_protocol: str | None = None) -> Proxy | None:
    """one `protocol://ip:port` (or bare `ip:port`) line, or None for junk."""
    line = line.strip()
    if not line or line.startswith("#"):
        return None
    if "://" not in line:
        if not default_protocol:
            return None
        line = f"{default_protocol}://{line}"
    try:
        up = upstream.Upstream.parse(line)
    except ValueError:
        return None
    return Proxy(up.protocol, up.host, up.port, user=up.user, pwd=up.pwd)


def parse_text(text: str, default_protocol: str | None = None) -> list[Proxy]:
    return dedupe(p for line in text.splitlines() if (p := parse_line(line, default_protocol)))


def parse_json(text: str) -> list[Proxy]:
    """proxyscrape's v4 json: {"proxies": [{"protocol", "ip", "port", "ip_data": {...}}]}."""
    data = json.loads(text)
    out = []
    for item in data.get("proxies", []):
        protocol = str(item.get("protocol", "")).lower()
        try:
            port = int(item.get("port"))
        except (TypeError, ValueError):
            continue
        host = str(item.get("ip", ""))
        if protocol not in PROTOCOLS or not host or not 0 < port < 65536:
            continue
        country = str((item.get("ip_data") or {}).get("countryCode") or "").lower()
        out.append(Proxy(protocol, host, port, country))
    return dedupe(out)


def parse_any(text: str, default_protocol: str | None = None) -> list[Proxy]:
    if text.lstrip().startswith("{"):
        return parse_json(text)
    return parse_text(text, default_protocol)


def dedupe(proxies) -> list[Proxy]:
    seen: dict[tuple, Proxy] = {}
    for p in proxies:
        seen.setdefault(p.key, p)
    return list(seen.values())


async def fetch(url: str = PROXYSCRAPE, timeout: float = 30) -> list[Proxy]:
    r = await upstream.http_get(url, timeout)
    if r.status != 200:
        raise upstream.ProxyError(f"endpoint answered {r.status}")
    return parse_any(r.text())


def merge(old: list[Proxy], new: list[Proxy]) -> list[Proxy]:
    """new list, but keep test results for proxies we already knew."""
    known = {p.key: p for p in old}
    out = []
    for p in new:
        before = known.get(p.key)
        if before:
            before.country = p.country or before.country
            out.append(before)
        else:
            out.append(p)
    return out


# ── filters and ranking ───────────────────────────────────────────────────


@dataclass
class Filter:
    protocol: str | None = None  # None = all
    text: str = ""  # matches country code, ip or port

    def matches(self, p: Proxy) -> bool:
        if self.protocol and p.protocol != self.protocol:
            return False
        t = self.text.strip().lower()
        if t:
            if len(t) == 2 and t.isalpha():
                return p.country == t
            return t in p.address.lower() or t == p.country
        return True

    def next_protocol(self) -> None:
        order = [None, *PROTOCOLS]
        self.protocol = order[(order.index(self.protocol) + 1) % len(order)]


def rank_key(p: Proxy):
    # alive (fastest first), then leaking, then testing, unknown, dead
    if p.state == ALIVE:
        group = 1 if p.leaks else 0
    else:
        group = {TESTING: 2, UNKNOWN: 3, DEAD: 4}.get(p.state, 4)
    return (group, p.latency_ms if p.latency_ms is not None else float("inf"), p.url)


def ranked(proxies: list[Proxy], f: Filter | None = None) -> list[Proxy]:
    f = f or Filter()
    return sorted((p for p in proxies if f.matches(p)), key=rank_key)


def best(proxies: list[Proxy], f: Filter | None = None) -> Proxy | None:
    """the fastest alive proxy that doesn't leak the real ip."""
    for p in ranked(proxies, f):
        if p.state == ALIVE and not p.leaks:
            return p
    return None


def copy_formats(p: Proxy) -> list[tuple[str, str]]:
    """(text to copy, label) for the copy menu."""
    return [
        (p.url, ""),
        (p.address, ""),
        (f"{p.protocol} {p.host} {p.port}", "proxychains line"),
    ]
