"""`y` on a proxy: pick a format, copy it."""

from __future__ import annotations

import shutil
import subprocess

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.screen import ModalScreen
from textual.widgets import Static

from ..feed import Proxy, copy_formats
from .style import keys

# tried in order after the terminal's own clipboard (osc 52)
CLIPBOARD_TOOLS = [["wl-copy"], ["xclip", "-selection", "clipboard"], ["xsel", "--clipboard", "--input"]]


def clipboard_tool(which=shutil.which) -> str | None:
    """the first clipboard tool found, or None."""
    return next((cmd[0] for cmd in CLIPBOARD_TOOLS if which(cmd[0])), None)


def copy_text(app, text: str) -> str | None:
    """osc 52 asks the terminal to copy (works over ssh too); the system
    tools cover terminals that ignore it (gnome terminal, ptyxis).
    returns the tool that copied, or None when only osc 52 was tried."""
    app.copy_to_clipboard(text)
    for cmd in CLIPBOARD_TOOLS:
        if shutil.which(cmd[0]):
            try:
                r = subprocess.run(cmd, input=text.encode(), timeout=2, check=False,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                if r.returncode == 0:
                    return cmd[0]
            except (OSError, subprocess.TimeoutExpired):
                continue
    return None


class CopyMenu(ModalScreen[str | None]):
    DEFAULT_CSS = """
    CopyMenu { align: center middle; }
    CopyMenu > Static {
        width: auto;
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
        Binding("enter,y", "pick", show=False),
        Binding("escape,q", "close", show=False),
    ]

    def __init__(self, proxy: Proxy) -> None:
        super().__init__()
        self.formats = copy_formats(proxy)
        self.cursor = 0

    def compose(self) -> ComposeResult:
        yield Static()

    def on_mount(self) -> None:
        box = self.query_one(Static)
        box.border_title = "copy as"
        box.border_subtitle = keys(("enter", "copy"), ("esc", "back"))
        self.draw()

    def draw(self) -> None:
        width = max(len(t) for t, _ in self.formats)
        lines = []
        for i, (text, label) in enumerate(self.formats):
            here = i == self.cursor
            t = Text("▸ " if here else "  ", style="bold" if here else "")
            t.append(f"{text:<{width}}", style="bold" if here else "")
            if label:
                t.append(f"   ({label})", style="dim")
            lines.append(t)
        self.query_one(Static).update(Text("\n").join(lines))

    def action_move(self, step: int) -> None:
        self.cursor = (self.cursor + step) % len(self.formats)
        self.draw()

    def action_pick(self) -> None:
        self.dismiss(self.formats[self.cursor][0])

    def action_close(self) -> None:
        self.dismiss(None)
