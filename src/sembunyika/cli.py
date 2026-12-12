"""cli mode: the same features without the tui.

    sembunyika fetch [--protocol socks5] [--country sg] [-o file]
    sembunyika test <proxy|file>...
    sembunyika run [--proxy P] [--protocol …] [--country …] [--mode auto|browser] [--failover] -- <cmd> [args]
"""

from __future__ import annotations

import argparse
import asyncio
import os
import signal
import sys
import time
from pathlib import Path

from . import feed, force, health, inspect_tls, launch, netns, relay, tester

MODES = launch.MODES
browser_for = launch.browser_for


def err(*a, end: str = "\n") -> None:
    """messages go to stderr, so stdout stays clean for piping proxy lists."""
    print(*a, file=sys.stderr, end=end, flush=True)


def proxy_line(p: feed.Proxy) -> str:
    ms = f"{p.latency_ms:.0f}ms" if p.latency_ms is not None else "─"
    flag = "  ! leaks ip" if p.leaks else ""
    return f"{p.url:<32} {p.country or '─':<3} {ms:>7}{flag}"


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="sembunyika",
        description="hide me: launch apps through a proxy you pick. no command opens the tui.",
    )
    sub = ap.add_subparsers(dest="cmd")

    def filters(p):
        p.add_argument("--protocol", choices=feed.PROTOCOLS, help="only this protocol")
        p.add_argument("--country", help="only this two-letter country code, e.g. sg")
        p.add_argument("-t", "--timeout", type=float, default=tester.TIMEOUT, help="seconds per test")

    f = sub.add_parser("fetch", help="fetch proxies from proxyscrape, test them, print the working ones")
    filters(f)
    f.add_argument("-o", "--output", help="also write the working proxies (one url per line) here")
    f.add_argument("--all", action="store_true", help="also print dead proxies")

    t = sub.add_parser("test", help="test the given proxies (urls, or files with one per line)")
    t.add_argument("proxies", nargs="+")
    t.add_argument("-t", "--timeout", type=float, default=tester.TIMEOUT)

    r = sub.add_parser("run", help="launch an app through a proxy")
    filters(r)
    r.add_argument("--proxy", help="use this proxy (protocol://ip:port). default: the fastest working one")
    r.add_argument("--mode", choices=MODES, default="auto")
    r.add_argument("--failover", action="store_true", help="if the proxy dies, move to the next one instead of blocking")
    r.add_argument("--inspect", action="store_true",
                   help="decrypt https with sembunyika's own ca and print each request (opt-in)")
    r.add_argument("-v", "--verbose", action="store_true", help="print every connection (cli tools only print failures)")
    r.add_argument("command", nargs=argparse.REMAINDER, help="-- <cmd> [args]")
    return ap


def make_filter(a) -> feed.Filter:
    return feed.Filter(a.protocol, (a.country or "").lower())


async def fetch_and_test(a, quiet: bool = False) -> tuple[list[feed.Proxy], str | None]:
    try:
        real = await tester.real_ip()
    except Exception as e:  # noqa: BLE001
        real = None
        err(f"! could not get your real ip ({tester.describe(e)}): leak checks are off")
    proxies = feed.ranked(await feed.fetch(), make_filter(a))
    if not quiet:
        err(f"fetched {len(proxies)} proxies from proxyscrape.com, testing…")
    done = 0

    def progress(_p):
        nonlocal done
        done += 1
        if not quiet and sys.stderr.isatty():
            alive = sum(p.state == feed.ALIVE for p in proxies)
            err(f"\r  {done}/{len(proxies)} tested · {alive} alive", end="")

    await tester.test_all(proxies, real, on_result=progress, timeout=a.timeout)
    if not quiet and sys.stderr.isatty():
        err("")
    return feed.ranked(proxies), real


async def cmd_fetch(a) -> int:
    proxies, _ = await fetch_and_test(a)
    working = [p for p in proxies if p.state == feed.ALIVE and not p.leaks]
    for p in proxies:
        if a.all or (p.state == feed.ALIVE):
            print(proxy_line(p) + ("" if p.state == feed.ALIVE else f"  dead: {p.error}"))
    if a.output:
        Path(a.output).write_text("".join(p.url + "\n" for p in working))
        err(f"wrote {len(working)} working proxies to {a.output}")
    err(f"{len(working)} working, {sum(p.leaks for p in proxies)} leaking, of {len(proxies)}")
    return 0 if working else 1


def read_proxies(items: list[str]) -> list[feed.Proxy]:
    out = []
    for item in items:
        if "://" not in item and Path(item).is_file():
            out += feed.parse_any(Path(item).read_text())
        elif p := feed.parse_line(item, "http"):
            out.append(p)
        else:
            err(f"! skipped {item!r}: not a proxy url or a file")
    return feed.dedupe(out)


async def cmd_test(a) -> int:
    proxies = read_proxies(a.proxies)
    if not proxies:
        err("no proxies to test")
        return 2
    try:
        real = await tester.real_ip()
    except Exception:  # noqa: BLE001
        real = None
    await tester.test_all(proxies, real, timeout=a.timeout)
    for p in feed.ranked(proxies):
        if p.state == feed.ALIVE:
            print(f"ok    {proxy_line(p)}  exit ip {p.exit_ip}")
        else:
            print(f"dead  {p.url:<32} {p.error}")
    return 0 if any(p.state == feed.ALIVE for p in proxies) else 1


async def pick_proxy(a) -> tuple[feed.Proxy | None, list[feed.Proxy], str | None]:
    """--proxy if given (tested first), else the fastest working one."""
    if a.proxy:
        proxy = feed.parse_line(a.proxy)
        if proxy is None:
            err(f"! not a proxy url: {a.proxy}")
            return None, [], None
        try:
            real = await tester.real_ip()
        except Exception:  # noqa: BLE001
            real = None
        await tester.test_proxy(proxy, real, a.timeout)
        if proxy.state != feed.ALIVE:
            err(f"! {proxy.url} doesn't work: {proxy.error}")
            return None, [], real
        if proxy.leaks:
            err(f"! {proxy.url} leaks your real ip, refusing to use it")
            return None, [], real
        return proxy, [proxy], real
    pool, real = await fetch_and_test(a)
    proxy = feed.best(pool, make_filter(a))
    if proxy is None:
        err("! no working proxy matches")
    return proxy, pool, real


async def cmd_run(a) -> int:
    command = a.command[1:] if a.command[:1] == ["--"] else a.command
    if not command:
        err("nothing to run. usage: sembunyika run -- firefox")
        return 2
    choice = launch.pick_mode(command[0], a.mode)
    if choice.mode is None:
        err(f"! {choice.reason}")
        return 2
    if choice.mode == "force" and netns.find_tun2socks() is None:
        err(f"! {netns.TUN2SOCKS_HELP}")
        return 2
    browser = None
    if choice.mode in ("browser", "force") and browser_for(command[0]):
        browser = launch.find_browser(browser_for(command[0]))
        if browser is None:
            err(f"! {command[0]} not found")
            return 2
    lib = None
    if choice.mode == "preload":
        try:
            lib = launch.preload_library()
        except launch.PreloadError as e:
            err(f"! {e}")
            return 2

    proxy, pool, real = await pick_proxy(a)
    if proxy is None:
        return 1
    err(f"{'auto: ' if a.mode == 'auto' else ''}{choice.mode} ({choice.reason}) · {proxy_line(proxy).strip()}")

    conns: list[relay.Conn] = []

    async def check(p):
        await tester.test_proxy(p, real, a.timeout)
        return p.state == feed.ALIVE and not p.leaks

    def on_event(route, c):
        if c.request:
            err(f"sembunyika: {time.strftime('%H:%M:%S')}  {c.request}  {c.status}")
            return
        if c.note:
            err(f"sembunyika: {time.strftime('%H:%M:%S')}  ! {c.note}")
        elif c.ended is not None:
            conns.append(c)
            if a.verbose or choice.mode == "browser" or c.status != "ok":
                err(f"sembunyika: {time.strftime('%H:%M:%S', time.localtime(c.started))}  {c.target:<40} "
                    f"↑ {c.up:>8} B  ↓ {c.down:>8} B  {c.duration:5.1f}s  {c.status}")

    r = relay.Relay(on_event=on_event, check=check, on_dead=lambda route: err(
        "sembunyika: ! proxy dead: traffic blocked (kill switch). use --failover to move to the next proxy instead"),
        pick_next=lambda route: feed.best([p for p in pool if p is not route.proxy], make_filter(a)))
    name = browser.name if browser else os.path.basename(command[0])
    route = await r.add(name, proxy)
    route.failover = a.failover
    launched = None
    code = 0
    forced = None
    inspector = inspect_tls.make_inspector(r, inspect_tls.ca_dir(netns.real_user().home)) if a.inspect else None

    async def attach(rt):
        if inspector is None:
            return None
        await inspect_tls.attach(r, inspector, rt)
        return inspector.confdir / inspect_tls.CA_NAME

    try:
        if choice.mode == "force":
            urls = [x for x in command[1:] if "://" in x]
            extra = [x for x in command[1:] if "://" not in x]
            await r.remove(route)  # force mode makes its own route on the namespace's address
            forced = await force.start(r, name, proxy, browser=browser,
                                       argv=None if browser else command,
                                       url=urls[0] if urls else launch.START_URL,
                                       extra_args=extra, stdio_inherit=True, before_launch=attach)
            route = forced.route
            route.failover = a.failover
            process = forced.launched.process
            err(f"{name} started in its own network ({forced.net.name}). close it or press ctrl+c to stop.")
        elif browser:
            # a url argument replaces the start page; other arguments go to the browser
            urls = [x for x in command[1:] if "://" in x]
            extra = [x for x in command[1:] if "://" not in x]
            ca = await attach(route)
            launched = launch.prepare(browser, route.port, urls[0] if urls else launch.START_URL, inspect_ca=ca)
            launched.argv[len(browser.exe):len(browser.exe)] = extra
            await launch.start(launched)
            process = launched.process
            err(f"{browser.name} started on relay port {route.port}. close it or press ctrl+c to stop.")
        else:
            ca = await attach(route)
            process = await launch.start_preload(command, lib, route.port,
                                                 extra_env=inspect_tls.tool_env(ca) if ca else None)
        loop = asyncio.get_running_loop()
        loop.add_signal_handler(signal.SIGINT, process.terminate)
        code = await process.wait()
    except (netns.ForceError, inspect_tls.InspectError) as e:
        err(f"! {e}")
        code = 2
    finally:
        if forced:
            await forced.stop(r)
        if inspector:
            await inspector.stop()
        await r.stop()
        if launched:
            launched.cleanup()
    if choice.mode in ("preload", "force") and not browser:
        ok = sum(c.status == "ok" for c in conns)
        err(f"sembunyika: {len(conns)} connections through {route.proxy.url}, {ok} ok, "
            f"{len(conns) - ok} failed or blocked")
    return code if code >= 0 else 128 - code


def run_cli(argv: list[str]) -> int:
    a = build_parser().parse_args(argv)
    handler = {"fetch": cmd_fetch, "test": cmd_test, "run": cmd_run}[a.cmd]
    try:
        return asyncio.run(handler(a))
    except KeyboardInterrupt:
        return 130
