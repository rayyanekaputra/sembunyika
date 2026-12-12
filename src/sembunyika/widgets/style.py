"""colors and key hints, shared by every widget (same palette as logski)."""

from rich.markup import escape

GREEN = "#87d787"
RED = "#ff5f5f"
AMBER = "#ffaf00"
ACCENT = "#5fafff"


def keys(*pairs: tuple[str, str]) -> str:
    """key in bold, then what it does: `space pause  esc back`."""
    return "  ".join(f"[b]{escape(k)}[/b] {escape(v)}" for k, v in pairs)
