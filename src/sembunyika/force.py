"""force mode, start to finish: namespace + relay port + tun2socks + the app.
used by both the cli and the tui."""

from __future__ import annotations

import asyncio
import itertools
from dataclasses import dataclass
from pathlib import Path

from . import launch, netns
from .feed import Proxy
from .relay import Relay, Route

_index = itertools.count()


@dataclass
class Forced:
    route: Route
    launched: launch.Launched
    net: netns.ForceNet

    async def stop(self, relay: Relay) -> None:
        p = self.launched.process
        if p is not None and p.returncode is None:
            p.terminate()
        await self.net.teardown()
        await relay.remove(self.route)
        self.launched.cleanup()


async def start(relay: Relay, name: str, proxy: Proxy, *, browser: launch.Browser | None = None,
                argv: list[str] | None = None, url: str = launch.START_URL,
                extra_args: list[str] | None = None,
                stdio_inherit: bool = False, log_path: Path | None = None,
                runner: netns.Runner = netns.run) -> Forced:
    binary = netns.find_tun2socks()
    if binary is None:
        raise netns.ForceError(netns.TUN2SOCKS_HELP)
    user = netns.real_user()
    net = netns.ForceNet(next(_index), runner=runner)
    await asyncio.to_thread(net.setup)
    route = None
    try:
        route = await relay.add(name, proxy, host=net.host_ip)
        await net.start_tun2socks(binary, route.port)
        if browser is not None:
            # the browser still gets its socks profile (readable log, remote dns);
            # the namespace makes sure nothing else can leave
            launched = launch.prepare(browser, route.port, url, home=user.home,
                                      host=net.host_ip, owner=(user.uid, user.gid))
            launched.argv[len(browser.exe):len(browser.exe)] = extra_args or []
            cmd = launched.argv
        else:
            launched = launch.Launched(None, None, argv=list(argv or []), log=log_path)
            cmd = launched.argv
        launched.process = await launch.start_force(cmd, net, user, stdio_inherit, log_path)
        return Forced(route, launched, net)
    except BaseException:
        await net.teardown()
        if route is not None:
            await relay.remove(route)
        raise
