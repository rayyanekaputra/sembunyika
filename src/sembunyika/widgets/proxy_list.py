"""the proxies tab: filter row, then the ranked list."""

from __future__ import annotations

import time

from rich.text import Text
from textual.reactive import reactive
from textual.widget import Widget

from ..feed import ALIVE, DEAD, PROTOCOLS, TESTING, Filter, Proxy, ranked
from .style import AMBER, GREEN, RED

ADDR_W = 22


def status_text(p: Proxy) -> Text:
    if p.state == ALIVE and p.leaks:
        return Text("! leaks ip", style=f"bold {AMBER}")
    if p.state == ALIVE:
        return Text("● alive", style=GREEN)
    if p.state == DEAD:
        return Text("○ dead", style=RED)
    if p.state == TESTING:
        return Text("◌ testing", style=AMBER)
    return Text("○ untested", style="dim")


def ago(t: float | None) -> str:
    if t is None:
        return "never"
    s = int(time.time() - t)
    if s < 60:
        return "just now"
    return f"{s // 60}m ago"


class ProxyList(Widget):
    """draws only the rows that fit; the cursor follows a proxy, not an index,
    so the selection stays put while results re-sort the list."""

    DEFAULT_CSS = "ProxyList { height: 1fr; }"

    version: reactive[int] = reactive(0)  # bump to repaint

    def __init__(self, **kw) -> None:
        super().__init__(**kw)
        self.proxies: list[Proxy] = []
        self.filter = Filter()
        self.rows: list[Proxy] = []
        self.cursor = 0
        self.selected_key: tuple | None = None
        self.top = 0
        self.fetched_at: float | None = None
        self.status = "fetching proxies…"
        self.inline_error = True  # off while the detail panel shows it

    # ── data ──
    def set_proxies(self, proxies: list[Proxy]) -> None:
        self.proxies = proxies
        self.changed()

    def changed(self) -> None:
        self.rows = ranked(self.proxies, self.filter)
        if self.selected_key is not None:
            for i, p in enumerate(self.rows):
                if p.key == self.selected_key:
                    self.cursor = i
                    break
        self.cursor = max(0, min(self.cursor, len(self.rows) - 1))
        self.version += 1

    def selected(self) -> Proxy | None:
        return self.rows[self.cursor] if self.rows else None

    def move(self, step: int) -> None:
        if not self.rows:
            return
        self.cursor = max(0, min(self.cursor + step, len(self.rows) - 1))
        self.selected_key = self.rows[self.cursor].key
        self.version += 1

    def page(self) -> int:
        return max(1, self.size.height - 2)

    # ── drawing ──
    def header(self) -> Text:
        t = Text()
        for i, name in enumerate([None, *PROTOCOLS]):
            if i:
                t.append(" · ", style="dim")
            label = name or "all"
            t.append(label, style="bold" if self.filter.protocol == name else "dim")
        if self.filter.text:
            t.append("   filter ", style="dim")
            t.append(self.filter.text, style="bold")
        alive = sum(p.state == ALIVE for p in self.proxies)
        testing = sum(p.state == TESTING for p in self.proxies)
        right = Text(style="dim")
        if self.proxies:
            right.append(f"{alive} alive · {len(self.proxies)}")
            right.append(f" · testing {testing}" if testing else f" · {ago(self.fetched_at)}")
        else:
            right.append(self.status)
        gap = max(3, self.size.width - t.cell_len - right.cell_len)
        return t + Text(" " * gap) + right

    def row(self, p: Proxy, here: bool) -> Text:
        t = Text("▸ " if here else "  ", style="bold" if here else "")
        addr = p.address if len(p.address) <= ADDR_W else p.address[: ADDR_W - 1] + "…"
        t.append(f"{p.protocol:<7}{addr:<{ADDR_W + 2}}", style="bold" if here else "")
        t.append(f"{p.country or '─':<4}", style="dim" if not p.country else "")
        ms = f"{p.latency_ms:.0f}ms" if p.latency_ms is not None else ("…" if p.state == TESTING else "─")
        t.append(f"{ms:>6}  ", style="bold" if here and p.latency_ms else "")
        t.append_text(status_text(p))
        if here and self.inline_error and p.state == DEAD and p.error:
            t.append(f"  {p.error}", style="italic dim")
        return t

    def render(self) -> Text:
        _ = self.version
        lines = [self.header(), Text("")]
        if not self.rows:
            msg = "no proxies match the filter" if self.proxies else self.status
            lines.append(Text(msg, style="italic dim"))
            return Text("\n").join(lines)
        n = self.page()
        if self.cursor < self.top:
            self.top = self.cursor
        elif self.cursor >= self.top + n:
            self.top = self.cursor - n + 1
        self.top = max(0, min(self.top, max(0, len(self.rows) - n)))
        for i in range(self.top, min(len(self.rows), self.top + n)):
            lines.append(self.row(self.rows[i], i == self.cursor))
        return Text("\n").join(lines)
