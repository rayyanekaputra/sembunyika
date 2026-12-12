"""the left column: cat, description, credits."""

from __future__ import annotations

import textwrap
from importlib.resources import files

from rich.text import Text
from textual.widgets import Static

DESCRIPTION = "mean `hide me` in makassar-bahasa dialect."
SOURCE = "proxies from proxyscrape.com"
WIDTH = 20  # text wraps at this width, the cat is narrower


def load_cat() -> list[str]:
    # importlib.resources finds files shipped inside the package, wherever it
    # was installed (or compiled to, with nuitka's --include-package-data)
    raw = files("sembunyika").joinpath("assets/cat.txt").read_text("utf-8")
    return raw.rstrip("\n").splitlines()


def wrap(text: str) -> list[str]:
    return textwrap.wrap(text, WIDTH)


class Side(Static):
    DEFAULT_CSS = """
    Side { width: auto; min-width: 22; padding: 1 2 0 0; }
    """

    def on_mount(self) -> None:
        t = Text()
        for line in load_cat():
            t.append(line + "\n")
        t.append("\n")
        for line in wrap(DESCRIPTION):
            t.append(line + "\n", style="italic dim")
        t.append("\n")
        t.append("created by\nrayyanekaputra\nand opus 5.5\n", style="dim")
        t.append("\n")
        t.append("proxies from\nproxyscrape.com", style="dim")
        self.update(t)
