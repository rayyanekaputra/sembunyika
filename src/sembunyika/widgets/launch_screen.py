"""`a` / `enter`: launch an app through a proxy."""

from __future__ import annotations

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.screen import ModalScreen
from textual.widgets import Static

from ..feed import Proxy
from .style import RED, keys


def proxy_line(p: Proxy | None) -> Text:
    if p is None:
        return Text("no working proxy yet, wait for the tests", style=f"italic {RED}")
    t = Text(f"{p.protocol} {p.address}")
    if p.country:
        t.append(f"  {p.country}", style="dim")
    if p.latency_ms is not None:
        t.append(f"  {p.latency_ms:.0f}ms", style="dim")
    return t


class LaunchScreen(ModalScreen[tuple[str, bool] | None]):
    """returns (browser name, failover) to launch, or None."""

    DEFAULT_CSS = """
    LaunchScreen { align: center middle; }
    LaunchScreen > Static {
        width: 62;
        height: auto;
        padding: 1 2;
        border: round $foreground 40%;
        border-subtitle-align: right;
        background: $surface;
    }
    """
    BINDINGS = [
        Binding("up,k", "move(-1)", show=False),
        Binding("down,j", "move(1)", show=False),
        Binding("left,right,h,l", "toggle_failover", show=False),
        Binding("enter", "launch", show=False),
        Binding("escape,q", "close", show=False),
    ]

    def __init__(self, browsers: list[str], proxy: Proxy | None) -> None:
        super().__init__()
        self.browsers = browsers
        self.proxy = proxy
        self.cursor = 0
        self.failover = False  # default: kill switch

    def compose(self) -> ComposeResult:
        yield Static()

    def on_mount(self) -> None:
        box = self.query_one(Static)
        box.border_title = "launch an app"
        pairs = [("↑↓", "app")] if len(self.browsers) > 1 else []
        pairs.append(("←→", "if dead"))
        if self.browsers and self.proxy:
            pairs.append(("enter", "launch"))
        box.border_subtitle = keys(*pairs, ("esc", "back"))
        self.draw()

    def draw(self) -> None:
        t = Text()
        t.append("app      ", style="dim")
        if not self.browsers:
            t.append("no browser found", style=f"italic {RED}")
        for i, name in enumerate(self.browsers):
            if i:
                t.append("         ")
            here = i == self.cursor
            t.append(("▸ " if here else "  ") + name + "\n", style="bold" if here else "dim")
        if not self.browsers:
            t.append("\n")
        t.append("\nproxy    ", style="dim")
        t.append_text(proxy_line(self.proxy))
        t.append("\n\nmode     ", style="dim")
        t.append("auto: browser", style="bold")
        t.append("  temporary profile, no root\n", style="dim")
        t.append("\nif the proxy dies  ", style="dim")
        for i, label in enumerate(("block + warn", "failover")):
            here = (i == 1) == self.failover
            t.append(("▸ " if here else "  ") + label + "    ", style="bold" if here else "dim")
        hint = ("moves to the next working proxy with the same filters" if self.failover
                else "the app goes offline. never a direct connection")
        t.append("\n                  " + hint, style="italic dim")
        self.query_one(Static).update(t)

    def action_move(self, step: int) -> None:
        if self.browsers:
            self.cursor = (self.cursor + step) % len(self.browsers)
            self.draw()

    def action_toggle_failover(self) -> None:
        self.failover = not self.failover
        self.draw()

    def action_launch(self) -> None:
        if self.browsers and self.proxy:
            self.dismiss((self.browsers[self.cursor], self.failover))

    def action_close(self) -> None:
        self.dismiss(None)
