"""textual app, screens, keybindings."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path

from textual import work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.screen import Screen
from textual.widgets import ContentSwitcher, Input, Static

from . import feed, force, health, inspect_tls, launch, netns, tester
from .health import Check
from .relay import Relay
from .widgets.apps_list import AppsList, Running
from .widgets.copy_menu import CopyMenu, copy_text
from .widgets.health_box import HealthBox
from .widgets.launch_screen import LaunchScreen
from .widgets.log_screen import LogScreen
from .widgets.proxy_detail import ProxyDetail
from .widgets.proxy_list import ProxyList
from .widgets.side import Side
from .widgets.style import keys

REFRESH_EVERY = 180  # seconds
MIN_W_WITH_SIDE = 80  # narrower terminals hide the left column
MIN_W_WITH_DETAIL = 130  # art 27 + list rows 56 + panel 46

TABS = ["proxies", "apps"]


def tilde(path: Path) -> str:
    """/home/you/x → ~/x, so notices don't show the username."""
    try:
        return "~/" + str(path.relative_to(Path.home()))
    except ValueError:
        return str(path)


class MainScreen(Screen):
    AUTO_FOCUS = None  # keys go to the screen, not the (hidden) filter input
    BINDINGS = [
        Binding("up,k", "move(-1)", show=False),
        Binding("down,j", "move(1)", show=False),
        Binding("pageup", "page(-1)", show=False),
        Binding("pagedown", "page(1)", show=False),
        Binding("home", "move(-100000)", show=False),
        Binding("end", "move(100000)", show=False),
        Binding("enter", "enter", show=False),
        Binding("a", "add", show=False),
        Binding("x", "stop_app", show=False),
        Binding("l", "all_logs", show=False),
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
                            with Horizontal(id="listrow"):
                                yield ProxyList(id="list")
                                yield ProxyDetail(id="detail")
                        yield AppsList(id="apps")

    def on_mount(self) -> None:
        self.draw_title()
        self.draw_tabs()
        self.refresh_footer()
        # the list bumps `version` on every move, filter and test result
        self.watch(self.plist, "version", lambda _: self.draw_detail())

    def draw_detail(self) -> None:
        p = self.plist.selected()
        used_by = [a.name for a in self.alist.apps
                   if not a.exited and p is not None and a.route.proxy.key == p.key]
        self.query_one(ProxyDetail).show(p, used_by)

    @property
    def plist(self) -> ProxyList:
        return self.query_one(ProxyList)

    @property
    def alist(self) -> AppsList:
        return self.query_one(AppsList)

    def on_resize(self) -> None:
        self.query_one("#side").display = self.size.width >= MIN_W_WITH_SIDE
        wide = self.size.width >= MIN_W_WITH_DETAIL
        self.query_one(ProxyDetail).display = wide
        self.plist.inline_error = not wide  # the panel shows the full error instead
        self.plist.version += 1

    def draw_title(self) -> None:
        running = [a for a in self.alist.apps if not a.exited]
        title = "[b]sembunyika[/b]"
        if running:
            n = len(running)
            title += f" ── [#87d787]●[/] relay · {n} app{'s' if n > 1 else ''}"
        self.query_one("#frame").border_title = title

    def draw_tabs(self) -> None:
        parts = []
        for name in TABS:
            parts.append(f"[b]\\[ {name} ][/b]" if name == self.tab else f"[dim]  {name}  [/dim]")
        self.query_one("#tabs", Static).update(" ".join(parts))

    def refresh_footer(self) -> None:
        if self.query_one("#filter").display:
            pairs = [("enter", "done"), ("esc", "close")]
        elif self.tab == "proxies":
            pairs = [("↑↓", "move"), ("enter", "use"), ("y", "copy"), ("t", "test"), ("/", "filter"),
                     ("p", "protocol"), ("r", "refresh"), ("tab", "apps"), ("q", "quit")]
        else:
            pairs = [("a", "add app")]
            if self.alist.apps:
                pairs = [("↑↓", "move"), ("enter", "live log"), ("l", "all logs"), ("x", "stop"), *pairs]
            pairs += [("tab", "proxies"), ("q", "quit")]
        self.query_one("#frame").border_subtitle = keys(*pairs)

    def apps_changed(self) -> None:
        self.alist.changed()
        self.draw_detail()
        self.draw_title()
        self.refresh_footer()

    # ── actions ──
    def on_proxies(self) -> bool:
        return self.tab == "proxies"

    def action_move(self, step: int) -> None:
        if self.on_proxies():
            self.plist.move(step)
        else:
            self.alist.move(step)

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

    def action_enter(self) -> None:
        if self.on_proxies():
            p = self.plist.selected()
            if p is not None:
                self.app.ask_launch(p)
        else:
            a = self.alist.selected()
            if a is not None:
                self.app.push_screen(LogScreen([a], a.name))

    def action_add(self) -> None:
        self.app.ask_launch(None)

    def action_all_logs(self) -> None:
        if not self.on_proxies() and self.alist.apps:
            self.app.push_screen(LogScreen(self.alist.apps, "all apps"))

    def action_stop_app(self) -> None:
        a = self.alist.selected() if not self.on_proxies() else None
        if a is not None and not a.exited:
            self.app.stop_app(a)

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
                if copy_text(self.app, text):
                    self.notify(f"copied {text}", timeout=3)
                else:
                    self.notify(f"{text}\n! copied with osc 52 only. if paste is empty, "
                                "install wl-clipboard: sudo apt install wl-clipboard",
                                severity="warning", timeout=10)

        self.app.push_screen(CopyMenu(p), done)

    def action_test(self) -> None:
        p = self.plist.selected() if self.on_proxies() else None
        if p is not None:
            self.app.test_one(p)

    def action_refresh(self) -> None:
        if self.on_proxies():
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
    #listrow { height: 1fr; }
    #list { width: 1fr; }
    #tabs { height: 1; margin: 1 0; }
    #filter, #logfilter { display: none; margin: 0 0 1 0; border: tall $foreground 30%; }
    """
    BINDINGS = [Binding("ctrl+c", "quit", show=False)]

    def __init__(self, network: bool = True) -> None:
        super().__init__()
        self.network = network  # tests turn this off
        self.proxies: list[feed.Proxy] = []
        self.real_ip: str | None = None
        self.dirty = False
        self.inspector = None  # started on first inspected app
        self.relay = Relay(on_event=self.mark_dirty, check=self.check_proxy,
                           pick_next=self.next_proxy, on_dead=self.proxy_died)
        self.browsers: list[str] = []

    @property
    def main(self) -> MainScreen:
        return self.get_screen("main")  # type: ignore[return-value]

    async def on_mount(self) -> None:
        self.install_screen(MainScreen(), "main")
        await self.push_screen("main")  # waits until the screen is mounted
        box = self.main.query_one(HealthBox)
        for c in health.local_checks():
            box.set(c)
        self.browsers = [n for n in health.find_browsers() if launch.find_browser(n)]
        t2s = netns.find_tun2socks()
        box.set(Check("tun2socks", bool(t2s), t2s or "not found (force mode)"))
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
            self.main.alist.changed()

    def mark_dirty(self, *_args) -> None:
        self.dirty = True

    # ── feed ──
    # `exclusive=True` cancels a refresh still running when a new one starts
    @work(exclusive=True, group="feed")
    async def refresh_feed(self) -> None:
        box = self.main.query_one(HealthBox)
        plist = self.main.plist
        if self.real_ip is None:
            c = await health.real_ip_check()
            box.set(health.shown_real_ip(c))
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

    # ── apps ──
    def ask_launch(self, proxy: feed.Proxy | None) -> None:
        if proxy is not None and (proxy.state == feed.DEAD or proxy.leaks):
            why = "is dead" if proxy.state == feed.DEAD else "leaks your real ip"
            self.notify(f"{proxy.url} {why}. pick another one", severity="warning", timeout=4)
            return
        proxy = proxy or feed.best(self.proxies)

        def chosen(choice: tuple[str, str, bool, bool] | None) -> None:
            if not choice or not proxy:
                return
            kind, what, failover, inspect = choice
            if kind == "browser":
                self.launch_browser(what, proxy, failover, inspect)
            else:
                self.launch_command(what, proxy, failover, inspect)

        self.push_screen(LaunchScreen(self.browsers, proxy), chosen)

    async def inspect_route(self, route, inspect: bool):
        """turn on https inspection for a route; returns the ca path (or None)."""
        if not inspect:
            return None
        if self.inspector is None:
            self.inspector = inspect_tls.make_inspector(self.relay, inspect_tls.ca_dir(netns.real_user().home))
        await inspect_tls.attach(self.relay, self.inspector, route)
        return self.inspector.confdir / inspect_tls.CA_NAME

    @work(group="launch")
    async def launch_browser(self, name: str, proxy: feed.Proxy, failover: bool = False,
                             inspect: bool = False) -> None:
        b = launch.find_browser(name)
        if b is None:
            self.notify(f"{name} not found", severity="error")
            return
        if launch.pick_mode(name).mode == "force":
            await self.launch_forced(name, proxy, failover, browser=b, inspect=inspect)
            return
        route = await self.add_route(name, proxy, failover)
        try:
            ca = await self.inspect_route(route, inspect)
            launched = launch.prepare(b, route.port, inspect_ca=ca)
        except inspect_tls.InspectError as e:
            await self.relay.remove(route)
            self.notify(str(e), severity="error", timeout=10)
            return
        try:
            await launch.start(launched)
        except OSError as e:
            await self.relay.remove(route)
            launched.cleanup()
            self.notify(f"could not start {name}: {e}", severity="error")
            return
        self.started(Running(name, route, launched), proxy)
        self.notify(f"{name} → {proxy.url}", timeout=3)

    async def add_route(self, name: str, proxy: feed.Proxy, failover: bool):
        route = await self.relay.add(name, proxy)
        route.failover = failover
        f = self.main.plist.filter
        route.filter = feed.Filter(f.protocol, f.text)  # failover keeps these
        return route

    def started(self, app: Running, proxy: feed.Proxy) -> None:
        self.main.alist.apps.append(app)
        self.main.alist.cursor = len(self.main.alist.apps) - 1
        self.update_relay_check()
        self.main.apps_changed()
        if self.main.tab != "apps":
            self.main.action_switch_tab()
        self.watch_app(app)

    @work(group="launch")
    async def launch_command(self, cmdline: str, proxy: feed.Proxy, failover: bool = False,
                             inspect: bool = False) -> None:
        """any program, through the preload library. its output goes to a log
        file, since the tui owns the terminal."""
        import shlex

        try:
            argv = shlex.split(cmdline)
        except ValueError as e:
            self.notify(f"can't read that command: {e}", severity="error")
            return
        choice = launch.pick_mode(argv[0])
        if choice.mode == "force":
            name = Path(argv[0]).name
            log = Path(netns.real_user().home) / ".cache" / "sembunyika" / "logs" / f"{name}-{time.strftime('%Y%m%d-%H%M%S')}.log"
            await self.launch_forced(name, proxy, failover, argv=argv, log=log, inspect=inspect)
            return
        if choice.mode != "preload":
            self.notify(choice.reason, severity="error", timeout=6)
            return
        try:
            lib = await asyncio.to_thread(launch.preload_library)
        except launch.PreloadError as e:
            self.notify(str(e), severity="error", timeout=8)
            return
        name = Path(argv[0]).name
        route = await self.add_route(name, proxy, failover)
        log = Path.home() / ".cache" / "sembunyika" / "logs" / f"{name}-{time.strftime('%Y%m%d-%H%M%S')}.log"
        try:
            ca = await self.inspect_route(route, inspect)
            process = await launch.start_preload(argv, lib, route.port, stdio_inherit=False, log_path=log,
                                                 extra_env=inspect_tls.tool_env(ca) if ca else None)
        except OSError as e:
            await self.relay.remove(route)
            self.notify(f"could not start {name}: {e}", severity="error")
            return
        launched = launch.Launched(None, None, process, argv, log)
        self.started(Running(name, route, launched, mode="preload"), proxy)
        self.notify(f"{name} → {proxy.url} · output in {tilde(log)}", timeout=6)

    async def launch_forced(self, name, proxy, failover, browser=None, argv=None, log=None,
                            inspect: bool = False) -> None:
        async def before(route):
            return await self.inspect_route(route, inspect)

        try:
            forced = await force.start(self.relay, name, proxy, browser=browser, argv=argv, log_path=log,
                                       before_launch=before)
        except (netns.ForceError, inspect_tls.InspectError, OSError) as e:
            self.notify(str(e), severity="error", timeout=10)
            return
        forced.route.failover = failover
        f = self.main.plist.filter
        forced.route.filter = feed.Filter(f.protocol, f.text)
        app = Running(name, forced.route, forced.launched, mode="force")
        app.forced = forced
        self.started(app, proxy)
        self.notify(f"{name} → {proxy.url} in its own network ({forced.net.name})", timeout=5)

    @work(group="watch")
    async def watch_app(self, app: Running) -> None:
        """when the browser closes: stop its relay port, delete its profile."""
        if app.launched.process is not None:
            await app.launched.process.wait()
        await self.finish_app(app)

    async def finish_app(self, app: Running) -> None:
        if app.exited:
            return
        app.exited = True
        if app.route.inspect_port and self.inspector is not None:
            await self.inspector.remove(app.route.entry_port)
        if getattr(app, "forced", None):
            await app.forced.net.teardown()
        await self.relay.remove(app.route)
        app.launched.cleanup()
        self.update_relay_check()
        self.main.apps_changed()

    def stop_app(self, app: Running) -> None:
        p = app.launched.process
        if p is not None and p.returncode is None:
            p.terminate()  # watch_app finishes the cleanup

    # ── kill switch ──
    async def check_proxy(self, p: feed.Proxy) -> bool:
        await tester.test_proxy(p, self.real_ip)
        self.mark_dirty()
        return p.state == feed.ALIVE and not p.leaks

    def next_proxy(self, route) -> feed.Proxy | None:
        others = [p for p in self.proxies if p is not route.proxy]
        return feed.best(others, route.filter)

    def proxy_died(self, route) -> None:
        self.notify(
            f"{route.app}: proxy dead, traffic blocked. open its live log and press f to fail over",
            severity="warning", timeout=8,
        )
        self.main.apps_changed()

    def update_relay_check(self) -> None:
        n = sum(not a.exited for a in self.main.alist.apps)
        box = self.main.query_one(HealthBox)
        if n:
            box.set(Check("relay", True, f"127.0.0.1 · {n} app{'s' if n > 1 else ''}"))
        else:
            box.set(Check("relay", None, "not running"))

    async def action_quit(self) -> None:
        for a in self.main.alist.apps:
            if not a.exited:
                self.stop_app(a)
                a.launched.cleanup()
                if getattr(a, "forced", None):
                    await a.forced.net.teardown()
        if self.inspector is not None:
            await self.inspector.stop()
        await self.relay.stop()
        self.workers.cancel_all()
        await asyncio.sleep(0)
        self.exit()
