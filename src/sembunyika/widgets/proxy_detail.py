"""the panel beside the proxy list: everything we know about the selected proxy."""

from __future__ import annotations

import os

from rich.markup import escape
from rich.text import Text
from textual.widgets import Static

from ..feed import ALIVE, DEAD, TESTING, Proxy
from .proxy_list import status_text
from .style import AMBER, GREEN, keys

LABEL_W = 10
BAR_W = 8
SLOW_MS = 1500  # a full bar; also where the bar turns amber


def latency_bar(ms: float) -> Text:
    filled = max(1, min(BAR_W, round(ms / SLOW_MS * BAR_W)))
    color = GREEN if ms < SLOW_MS / 2 else AMBER
    return Text("▇" * filled, style=color) + Text("▁" * (BAR_W - filled), style="dim")


def detail_text(p: Proxy | None, used_by: list[str]) -> Text:
    if p is None:
        return Text("no proxy selected", style="italic dim")

    def row(label: str, value: Text | str) -> Text:
        t = Text(f"{label:<{LABEL_W}}", style="dim")
        return t + (value if isinstance(value, Text) else Text(value))

    lines = [row("country", p.country or Text("─", style="dim"))]

    if p.latency_ms is not None:
        lines.append(row("latency", Text(f"{p.latency_ms:.0f}ms   ") + latency_bar(p.latency_ms)))
    else:
        lines.append(row("latency", Text("…" if p.state == TESTING else "─", style="dim")))

    exit_ip = p.exit_ip
    if exit_ip and p.leaks and os.environ.get("SEMBUNYIKA_HIDE_IP") == "1":
        exit_ip = "hidden (your real ip)"  # a leaking proxy's exit ip is the user's own
    lines.append(row("exit ip", exit_ip or Text("─", style="dim")))

    status = status_text(p)
    if p.state == ALIVE and not p.leaks:
        status.append(" · no leak", style="dim")
    lines.append(row("status", status))
    if p.state == DEAD and p.error:
        lines.append(Text(" " * LABEL_W) + Text(p.error, style="italic dim"))

    lines.append(row("used by", ", ".join(used_by) if used_by else Text("nothing yet", style="dim")))
    return Text("\n").join(lines)


class ProxyDetail(Static):
    DEFAULT_CSS = """
    ProxyDetail {
        width: 44;
        height: auto;
        margin: 0 0 0 2;
        border: round $foreground 30%;
        border-title-color: $foreground 60%;
        border-subtitle-align: right;
        padding: 0 1;
    }
    """

    def show(self, p: Proxy | None, used_by: list[str]) -> None:
        self.border_title = escape(p.url) if p else ""
        self.border_subtitle = keys(("enter", "use"), ("y", "copy"), ("t", "test")) if p else ""
        self.update(detail_text(p, used_by))
