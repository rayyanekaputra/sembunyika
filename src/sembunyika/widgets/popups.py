"""popups."""

from __future__ import annotations

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.screen import ModalScreen
from textual.widgets import Static

from .style import ACCENT, AMBER, keys


def force_text() -> Text:
    t = Text()
    t.append(
        "\n"
        "force mode puts the app in its own network, where the\n"
        "only way out is through sembunyika. nothing can leak,\n"
        "not even dns. making that network needs root.\n"
        "\nrestart with:\n"
    )
    t.append("  sudo sembunyika", style=f"bold {ACCENT}")
    t.append("\n\napps still run as you, not as root.\n", style="dim")
    return t


class ForcePopup(ModalScreen[None]):
    """screen 4: force mode without root."""

    DEFAULT_CSS = f"""
    ForcePopup {{ align: center middle; }}
    ForcePopup > Static {{
        width: 60;
        height: auto;
        padding: 0 1;
        border: solid {AMBER};
        border-title-color: {AMBER};
        border-title-style: bold;
        border-subtitle-align: right;
        background: $surface;
    }}
    """
    BINDINGS = [Binding("escape,enter,q", "close", show=False)]

    def compose(self) -> ComposeResult:
        yield Static(force_text())

    def on_mount(self) -> None:
        box = self.query_one(Static)
        box.border_title = "! force mode needs root"
        box.border_subtitle = keys(("esc", "close"))

    def action_close(self) -> None:
        self.dismiss(None)
