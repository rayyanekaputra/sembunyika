"""textual app, screens, keybindings."""

from __future__ import annotations

import asyncio
import time

from textual import work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.screen import Screen
from textual.widgets import ContentSwitcher, Input, Static

from . import feed, health, tester
from .health import Check
from .widgets.copy_menu import CopyMenu, copy_text
from .widgets.health_box import HealthBox
from .widgets.proxy_list import ProxyList
from .widgets.side import Side
from .widgets.style import keys

REFRESH_EVERY = 180  # seconds
MIN_W_WITH_SIDE = 80  # narrower terminals hide the left column

TABS = ["proxies", "apps"]


class MainScreen(Screen):
    AUTO_FOCUS = None  # keys go to the screen, not the (hidden) filter input
    BINDINGS = [
        Binding("up,k", "move(-1)", show=False),
        Binding("down,j", "move(1)", show=False),
        Binding("pageup", "page(-1)", show=False),
        Binding("pagedown", "page(1)", show=False),
        Binding("home", "move(-100000)", show=False),
        Binding("end", "move(100000)", show=False),
        Binding("y", "copy", show=False),
        Binding("t", "test", show=False),
        Binding("slash", "filter", show=False),
        Binding("p", "protocol", show=False),
        Binding("r", "refresh", show=False),
        Binding("tab", "switch_tab", show=False, priority=True),
        Binding("escape", "close_filter", show=False),
        Binding("q", "app.quit", show=False),
    ]

    tab = "proxies"

    def compose(self) -> ComposeResult:
        with Vertical(id="frame"):
            with Horizontal(id="body"):
                yield Side(id="side")
                with Vertical(id="right"):
                    yield HealthBox(id="health")
                    yield Static(id="tabs")
                    with ContentSwitcher(initial="proxies", id="pages"):
                        with Vertical(id="proxies"):
                            # disabled while hidden, so it can never grab focus (and keys)
                            yield Input(placeholder="country (sg), ip or port", id="filter", disabled=True)
                            yield ProxyList(id="list")
                        yield Static(
                            "nothing launched yet.\nlaunching apps through a proxy is coming next.",
                            id="apps",
                        )

    def on_mount(self) -> None:
        self.query_one("#frame").border_title = "[b]sembunyika[/b]"
        self.draw_tabs()
        self.refresh_footer()

    @property
    def plist(self) -> ProxyList:
        return self.query_one(ProxyList)

    def on_resize(self) -> None:
        self.query_one("#side").display = self.size.width >= MIN_W_WITH_SIDE

    def draw_tabs(self) -> None:
        parts = []
        for name in TABS:
            parts.append(f"[b]\\[ {name} ][/b]" if name == self.tab else f"[dim]  {name}  [/dim]")
        self.query_one("#tabs", Static).update(" ".join(parts))

    def refresh_footer(self) -> None:
        if self.query_one("#filter").display:
            pairs = [("enter", "done"), ("esc", "close")]
        elif self.tab == "proxies":
            pairs = [("↑↓", "move"), ("y", "copy"), ("t", "test"), ("/", "filter"),
                     ("p", "protocol"), ("r", "refresh"), ("tab", "apps"), ("q", "quit")]
        else:
            pairs = [("tab", "proxies"), ("q", "quit")]
        self.query_one("#frame").border_subtitle = keys(*pairs)

    # ── actions ──
    def on_proxies(self) -> bool:
        return self.tab == "proxies"

    def action_move(self, step: int) -> None:
        if self.on_proxies():
            self.plist.move(step)

    def action_page(self, direction: int) -> None:
        if self.on_proxies():
            self.plist.move(direction * self.plist.page())

    def action_switch_tab(self) -> None:
        if self.query_one("#filter").display:
            return
        self.tab = TABS[(TABS.index(self.tab) + 1) % len(TABS)]
        self.query_one(ContentSwitcher).current = self.tab
        self.draw_tabs()
        self.refresh_footer()

    def action_protocol(self) -> None:
        if self.on_proxies():
            self.plist.filter.next_protocol()
            self.plist.changed()

    def action_filter(self) -> None:
        if not self.on_proxies():
            return
        box = self.query_one("#filter", Input)
        box.disabled = False
        box.display = True
        box.value = self.plist.filter.text
        box.focus()
        self.refresh_footer()

    def action_close_filter(self) -> None:
        box = self.query_one("#filter", Input)
        if box.display:
            box.display = False
            box.disabled = True
            self.set_focus(None)
            self.refresh_footer()

    def on_input_changed(self, event: Input.Changed) -> None:
        self.plist.filter.text = event.value
        self.plist.changed()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        self.action_close_filter()

    def action_copy(self) -> None:
        p = self.plist.selected() if self.on_proxies() else None
        if p is None:
            return

        def done(text: str | None) -> None:
            if text:
                copy_text(self.app, text)
                self.notify(f"copied {text}", timeout=3)

        self.app.push_screen(CopyMenu(p), done)

    def action_test(self) -> None:
        p = self.plist.selected() if self.on_proxies() else None
        if p is not None:
            self.app.test_one(p)

    def action_refresh(self) -> None:
        self.app.refresh_feed()


class Sembunyika(App):
    TITLE = "sembunyika"
    CSS = """
    Screen { background: $background; }
    #frame {
        border: solid $foreground 40%;
        border-title-align: left;
        border-subtitle-align: left;
        border-subtitle-color: $foreground;
        padding: 0 1 0 2;
    }
    #right { padding: 1 0 0 2; }
    #tabs { height: 1; margin: 1 0; }
    #filter { display: none; margin: 0 0 1 0; border: tall $foreground 30%; }
    #apps { color: $foreground 50%; text-style: italic; }
    """
    BINDINGS = [Binding("ctrl+c", "quit", show=False)]

    def __init__(self, network: bool = True) -> None:
        super().__init__()
        self.network = network  # tests turn this off
        self.proxies: list[feed.Proxy] = []
        self.real_ip: str | None = None
        self.dirty = False

    @property
    def main(self) -> MainScreen:
        return self.get_screen("main")  # type: ignore[return-value]

    async def on_mount(self) -> None:
        self.install_screen(MainScreen(), "main")
        await self.push_screen("main")  # waits until the screen is mounted
        box = self.main.query_one(HealthBox)
        for c in health.local_checks():
            box.set(c)
        box.set(Check("proxyscrape", None, "checking…"))
        box.set(Check("relay", None, "not running"))
        box.set(Check("real ip", None, "checking…"))
        # repaint at most 4 times a second while results stream in
        self.set_interval(0.25, self.repaint_if_dirty)
        if self.network:
            self.refresh_feed()
            self.set_interval(REFRESH_EVERY, self.refresh_feed)

    def repaint_if_dirty(self) -> None:
        if self.dirty:
            self.dirty = False
            self.main.plist.changed()

    def mark_dirty(self, _p=None) -> None:
        self.dirty = True

    # `exclusive=True` cancels a refresh still running when a new one starts
    @work(exclusive=True, group="feed")
    async def refresh_feed(self) -> None:
        box = self.main.query_one(HealthBox)
        plist = self.main.plist
        if self.real_ip is None:
            c = await health.real_ip_check()
            box.set(c)
            if c.ok is not False:
                self.real_ip = c.detail
        plist.status = "fetching proxies…"
        plist.changed()
        try:
            fresh = await feed.fetch()
        except Exception as e:  # noqa: BLE001 - shown in the ui
            box.set(Check("proxyscrape", False, tester.describe(e)))
            plist.status = f"could not fetch proxies: {tester.describe(e)}. press r to retry"
            plist.changed()
            return
        box.set(Check("proxyscrape", True, "reachable"))
        self.proxies = feed.merge(self.proxies, fresh)
        plist.fetched_at = time.time()
        plist.set_proxies(self.proxies)
        await tester.test_all(self.proxies, self.real_ip, on_result=self.mark_dirty)
        self.mark_dirty()

    @work(group="one")
    async def test_one(self, p: feed.Proxy) -> None:
        p.state = feed.TESTING
        self.main.plist.changed()
        await tester.test_proxy(p, self.real_ip)
        self.main.plist.changed()
        self.notify(f"{p.url}: {p.state}" + (f" ({p.error})" if p.error else ""), timeout=3)

    async def action_quit(self) -> None:
        self.workers.cancel_all()
        await asyncio.sleep(0)
        self.exit()
