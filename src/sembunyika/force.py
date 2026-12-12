"""force mode, start to finish: namespace + relay port + tun2socks + the app.
used by both the cli and the tui."""

from __future__ import annotations

import asyncio
import itertools
import os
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
                before_launch=None,  # async fn(route) -> Path | None: inspection ca to trust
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
        route.dns_host = netns.DNS_SERVER  # answered by the relay via doh
        await net.start_tun2socks(binary, route.port)
        ca = await before_launch(route) if before_launch else None
        if ca is not None:
            from . import inspect_tls

            os.chown(ca.parent, user.uid, user.gid)
            for f in ca.parent.iterdir():
                os.chown(f, user.uid, user.gid)
            if browser is None:
                user.env.update(inspect_tls.tool_env(ca))
        if browser is not None:
            # the browser still gets its socks profile (readable log, remote dns);
            # the namespace makes sure nothing else can leave
            launched = launch.prepare(browser, route.port, url, home=user.home,
                                      host=net.host_ip, owner=(user.uid, user.gid), inspect_ca=ca)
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
