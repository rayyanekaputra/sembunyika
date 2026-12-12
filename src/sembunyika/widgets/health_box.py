"""the health box: one check per row."""

from __future__ import annotations

from rich.text import Text
from textual.widgets import Static

from ..health import Check
from .style import GREEN, RED

NAME_W = 14


def check_row(c: Check) -> Text:
    if c.ok is True:
        mark, style = "✓", GREEN
    elif c.ok is False:
        mark, style = "✗", RED
    else:
        mark, style = "●", "dim"
    name = "not root" if c.name == "root" and c.ok is False else c.name
    t = Text()
    t.append(mark, style=f"bold {style}" if c.ok is not None else style)
    t.append(f" {name:<{NAME_W}}")
    t.append(c.detail, style="dim")
    return t


class HealthBox(Static):
    DEFAULT_CSS = """
    HealthBox {
        width: auto;
        min-width: 36;
        height: auto;
        border: round $foreground 30%;
        border-title-color: $foreground 60%;
        padding: 0 1;
    }
    """

    def __init__(self, **kw) -> None:
        super().__init__(**kw)
        self.checks: dict[str, Check] = {}
        self.order: list[str] = []

    def on_mount(self) -> None:
        self.border_title = "health"

    def set(self, c: Check) -> None:
        if c.name not in self.checks:
            self.order.append(c.name)
        self.checks[c.name] = c
        self.update(Text("\n").join(check_row(self.checks[n]) for n in self.order))
