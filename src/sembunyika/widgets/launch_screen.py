"""`a` / `enter`: launch an app through a proxy."""

from __future__ import annotations

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical as Vertical_
from textual.screen import ModalScreen
from textual.widgets import Input, Static

from ..feed import Proxy
from ..launch import NEEDS_ROOT, pick_mode
from .style import AMBER, RED, keys

OTHER = "other command…"


def proxy_line(p: Proxy | None) -> Text:
    if p is None:
        return Text("no working proxy yet, wait for the tests", style=f"italic {RED}")
    t = Text(f"{p.protocol} {p.address}")
    if p.country:
        t.append(f"  {p.country}", style="dim")
    if p.latency_ms is not None:
        t.append(f"  {p.latency_ms:.0f}ms", style="dim")
    return t


class LaunchScreen(ModalScreen[tuple[str, str, bool, bool] | None]):
    """returns (kind, what, failover, inspect): ("browser", "firefox", …) or
    ("command", "python3 iloveyou.py", …). None if cancelled."""

    DEFAULT_CSS = """
    LaunchScreen { align: center middle; }
    LaunchScreen > Vertical {
        width: 66;
        height: auto;
        border: round $foreground 40%;
        border-subtitle-align: right;
        background: $surface;
    }
    LaunchScreen #cmd { display: none; margin: 0 2; border: tall $foreground 30%; }
    LaunchScreen Static {
        width: 100%;
        height: auto;
        padding: 1 2;
    }
    """
    BINDINGS = [
        Binding("up,k", "move(-1)", show=False),
        Binding("down,j", "move(1)", show=False),
        Binding("left,right", "toggle_failover", show=False),
        Binding("ctrl+f", "toggle_failover", show=False, priority=True),
        Binding("ctrl+t", "toggle_inspect", show=False, priority=True),
        Binding("enter", "launch", show=False),
        Binding("escape,q", "close", show=False),
    ]

    def __init__(self, browsers: list[str], proxy: Proxy | None) -> None:
        super().__init__()
        self.browsers = browsers
        self.apps = [*browsers, OTHER]
        self.proxy = proxy
        self.cursor = 0
        self.failover = False  # default: kill switch
        self.inspect = False  # https inspection is opt-in

    def compose(self) -> ComposeResult:
        with Vertical_():
            yield Static(id="top")
            yield Input(placeholder="e.g. python3 iloveyou.py", id="cmd", disabled=True)
            yield Static(id="bottom")

    @property
    def on_other(self) -> bool:
        return self.apps[self.cursor] == OTHER

    def on_mount(self) -> None:
        self.query_one(Vertical_).border_title = "launch an app"
        self.draw()

    def draw_footer(self) -> None:
        pairs = [("↑↓", "app"), ("ctrl+f" if self.on_other else "←→", "if dead"), ("ctrl+t", "inspect")]
        if self.proxy:
            pairs.append(("enter", "launch"))
        self.query_one(Vertical_).border_subtitle = keys(*pairs, ("esc", "back"))

    def mode_line(self) -> Text:
        t = Text()
        if not self.on_other:
            choice = pick_mode(self.apps[self.cursor])
            t.append(f"auto: {choice.mode}", style="bold")
            t.append("  temporary profile, no root" if choice.mode == "browser"
                     else "  own network + temporary profile", style="dim")
            return t
        cmd = self.query_one("#cmd", Input).value.strip()
        if not cmd:
            t.append("auto", style="bold")
            t.append("  picked from the command", style="dim")
            return t
        choice = pick_mode(cmd.split()[0])
        if choice.mode is None:
            t.append("can't run: ", style=f"bold {RED}")
            t.append(choice.reason, style=RED)
        else:
            t.append(f"auto: {choice.mode}", style="bold")
            t.append(f"  {choice.reason}", style="dim")
        return t

    def draw(self) -> None:
        t = Text()
        t.append("\napp      ", style="dim")
        for i, name in enumerate(self.apps):
            if i:
                t.append("\n         ")
            here = i == self.cursor
            t.append(("▸ " if here else "  ") + name, style="bold" if here else "dim")
        if not self.browsers:
            t.append("\n           (no browser found)", style="italic dim")
        self.query_one("#top", Static).update(t)

        box = self.query_one("#cmd", Input)
        if self.on_other and box.disabled:
            box.disabled = False
            box.display = True
            box.focus()
        elif not self.on_other and not box.disabled:
            box.display = False
            box.disabled = True
            self.set_focus(None)

        t = Text()
        t.append("proxy    ", style="dim")
        t.append_text(proxy_line(self.proxy))
        t.append("\n\nmode     ", style="dim")
        t.append_text(self.mode_line())
        t.append("\n\nif the proxy dies  ", style="dim")
        for i, label in enumerate(("block + warn", "failover")):
            here = (i == 1) == self.failover
            t.append(("▸ " if here else "  ") + label + "    ", style="bold" if here else "dim")
        hint = ("moves to the next working proxy, same filters" if self.failover
                else "the app goes offline, never a direct connection")
        t.append("\n" + hint + "\n", style="italic dim")
        t.append("\ninspect https      ", style="dim")
        for i, label in enumerate(("off", "on")):
            here = (i == 1) == self.inspect
            t.append(("▸ " if here else "  ") + label + "    ", style="bold" if here else "dim")
        if self.inspect:
            t.append("\ndecrypts with sembunyika's own ca. pinned apps will refuse\n", style="italic dim")
        self.query_one("#bottom", Static).update(t)
        self.draw_footer()

    def action_move(self, step: int) -> None:
        self.cursor = (self.cursor + step) % len(self.apps)
        self.draw()

    def on_input_changed(self, event: Input.Changed) -> None:
        self.draw()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        self.action_launch()

    def action_toggle_failover(self) -> None:
        self.failover = not self.failover
        self.draw()

    def action_toggle_inspect(self) -> None:
        self.inspect = not self.inspect
        self.draw()

    def action_launch(self) -> None:
        if not self.proxy:
            return
        if self.on_other:
            cmd = self.query_one("#cmd", Input).value.strip()
            choice = pick_mode(cmd.split()[0]) if cmd else None
            if choice and choice.mode in ("preload", "force"):
                self.dismiss(("command", cmd, self.failover, self.inspect))
            elif choice and NEEDS_ROOT in choice.reason:
                from .popups import ForcePopup

                self.app.push_screen(ForcePopup())
            return
        self.dismiss(("browser", self.apps[self.cursor], self.failover, self.inspect))

    def action_close(self) -> None:
        self.dismiss(None)
