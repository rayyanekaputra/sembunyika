"""the live log: every connection an app opens, burp-style."""

from __future__ import annotations

import time

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.reactive import reactive
from textual.screen import Screen
from textual.widget import Widget
from textual.widgets import Input

from ..relay import Conn
from .apps_list import Running
from .style import AMBER, GREEN, RED, keys


def size(n: int) -> str:
    if n < 1024:
        return f"{n} B"
    if n < 1024 * 1024:
        return f"{n / 1024:.0f} KB"
    return f"{n / 1024 / 1024:.1f} MB"


def status_style(s: str) -> str:
    if s == "ok":
        return GREEN
    if s in ("open", "opening"):
        return AMBER
    return RED


def conn_row(c: Conn, host_w: int = 30) -> Text:
    t = Text()
    t.append(time.strftime("%H:%M:%S", time.localtime(c.started)) + "  ", style="dim")
    t.append(f"{c.app:<9}", style="dim")
    target = c.target if len(c.target) <= host_w else c.target[: host_w - 1] + "…"
    t.append(f"{target:<{host_w}}  ")
    if c.status.startswith(("failed", "blocked")):
        t.append(c.status, style=RED)
        return t
    t.append(f"↑ {size(c.up):<8}  ↓ {size(c.down):<8}  ", style="" if c.down else "dim")
    t.append(f"{c.duration:>5.1f}s  ", style="dim")
    t.append(c.status, style=status_style(c.status))
    return t


class LogView(Widget):
    DEFAULT_CSS = "LogView { height: 1fr; }"
    version: reactive[int] = reactive(0)

    def __init__(self, apps: list[Running], **kw) -> None:
        super().__init__(**kw)
        self.apps = apps
        self.text = ""
        self.frozen: list[Conn] | None = None  # set while paused

    def conns(self) -> list[Conn]:
        if self.frozen is not None:
            return self.frozen
        out = [c for a in self.apps for c in a.route.conns]
        out.sort(key=lambda c: c.id)
        return out

    def render(self) -> Text:
        _ = self.version
        rows = self.conns()
        if self.text:
            rows = [c for c in rows if self.text.lower() in c.target.lower()]
        if not rows:
            msg = "no connection matches the filter" if self.text else "waiting for connections…"
            return Text(msg, style="italic dim")
        tail = rows[-max(1, self.size.height):]
        return Text("\n").join(conn_row(c) for c in tail)


class LogScreen(Screen):
    AUTO_FOCUS = None
    BINDINGS = [
        Binding("space", "pause", show=False),
        Binding("slash", "filter", show=False),
        Binding("escape", "back", show=False),
        Binding("q", "app.quit", show=False),
    ]

    def __init__(self, apps: list[Running], title: str) -> None:
        super().__init__()
        self.apps = apps
        self.title_text = title

    def compose(self) -> ComposeResult:
        with Vertical(id="frame"):
            yield Input(placeholder="host contains…", id="logfilter", disabled=True)
            yield LogView(self.apps)

    @property
    def view(self) -> LogView:
        return self.query_one(LogView)

    def on_mount(self) -> None:
        self.set_interval(0.5, self.tick)
        self.draw_frame()

    def tick(self) -> None:
        self.view.version += 1
        self.draw_frame()

    def draw_frame(self) -> None:
        frame = self.query_one("#frame")
        live = any(not a.exited for a in self.apps)
        state = "[#ffaf00]❚❚ paused[/]" if self.view.frozen is not None else (
            "[#87d787]● live[/]" if live else "[dim]○ closed[/dim]")
        proxies = " · ".join(sorted({f"{a.route.proxy.protocol} {a.route.proxy.address}" for a in self.apps}))
        frame.border_title = f"[b]{self.title_text}[/b] {state} ── {proxies} ── kill switch"
        box = self.query_one("#logfilter", Input)
        if box.display and not box.disabled:
            frame.border_subtitle = keys(("enter", "done"), ("esc", "close"))
        else:
            frame.border_subtitle = keys(("space", "resume" if self.view.frozen is not None else "pause"),
                                         ("/", "filter"), ("esc", "back"))

    def action_pause(self) -> None:
        self.view.frozen = None if self.view.frozen is not None else list(self.view.conns())
        self.tick()

    def action_filter(self) -> None:
        box = self.query_one("#logfilter", Input)
        box.disabled = False
        box.display = True
        box.value = self.view.text
        box.focus()
        self.draw_frame()

    def close_filter(self) -> bool:
        box = self.query_one("#logfilter", Input)
        if box.display and not box.disabled:
            box.display = False
            box.disabled = True
            self.set_focus(None)
            self.draw_frame()
            return True
        return False

    def on_input_changed(self, event: Input.Changed) -> None:
        self.view.text = event.value
        self.view.version += 1

    def on_input_submitted(self, event: Input.Submitted) -> None:
        self.close_filter()

    def action_back(self) -> None:
        if not self.close_filter():
            self.app.pop_screen()
