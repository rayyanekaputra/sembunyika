"""the apps tab: apps launched through sembunyika."""

from __future__ import annotations

from dataclasses import dataclass

from rich.text import Text
from textual.reactive import reactive
from textual.widget import Widget

from ..launch import Launched
from ..relay import Route
from .style import GREEN, RED


@dataclass(eq=False)
class Running:
    name: str
    route: Route
    launched: Launched
    mode: str = "browser"
    exited: bool = False
    forced: object = None  # force.Forced, in force mode


class AppsList(Widget):
    DEFAULT_CSS = "AppsList { height: 1fr; }"

    version: reactive[int] = reactive(0)

    def __init__(self, **kw) -> None:
        super().__init__(**kw)
        self.apps: list[Running] = []
        self.cursor = 0

    def changed(self) -> None:
        self.cursor = max(0, min(self.cursor, len(self.apps) - 1))
        self.version += 1

    def selected(self) -> Running | None:
        return self.apps[self.cursor] if self.apps else None

    def move(self, step: int) -> None:
        if self.apps:
            self.cursor = max(0, min(self.cursor + step, len(self.apps) - 1))
            self.version += 1

    def row(self, a: Running, here: bool) -> Text:
        p = a.route.proxy
        t = Text("▸ " if here else "  ", style="bold" if here else "")
        t.append(f"{a.name:<10}", style="bold" if here else "")
        t.append(f"→ {p.protocol} {p.address:<22}  ", style="" if here else "dim")
        t.append(f"{a.mode:<9}", style="dim")
        t.append(f"{'failover' if a.route.failover else 'kill switch':<13}", style="dim")
        if a.route.inspect_port:
            t.append("inspect  ", style=f"bold")
        n = sum(not c.note for c in a.route.conns)
        if a.exited:
            t.append(f"○ closed · {n} conns", style="dim")
        elif a.route.dead:
            t.append("✗ blocked", style=f"bold {RED}")
        else:
            t.append("● ", style=GREEN)
            t.append(f"{n} conns · {a.route.active} open")
        return t

    def render(self) -> Text:
        _ = self.version
        if not self.apps:
            return Text(
                "nothing launched yet.\npress a to launch a browser through a proxy,\n"
                "or enter on a proxy in the proxies tab.",
                style="italic dim",
            )
        return Text("\n").join(self.row(a, i == self.cursor) for i, a in enumerate(self.apps))
