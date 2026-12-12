"""force mode: run an app in its own network namespace whose only way out is
a tun device that leads into sembunyika's relay.

a network namespace is a private copy of the network stack: its own
interfaces, routes and firewall. an app inside sees only what we put there:

    app ──▶ smbk0 (tun, default route) ──▶ tun2socks ──▶ relay (socks5) ──▶ proxy
                                      inside the namespace │ veth pair │ host

- a veth pair is a virtual cable: one end in the namespace, one on the host.
  the relay listens on the host end's address, so tun2socks (inside) can reach
  it. nothing else on the host end forwards anywhere.
- tun2socks (an existing binary, github.com/xjasonlyu/tun2socks) reads raw
  packets from the tun device and turns tcp flows into socks5 connections.
  setup follows its linux example: `ip tuntap add mode tun dev …`, an address
  in 198.18.0.0/15, then `tun2socks --device … --proxy socks5://host:port`.
- dns: `ip netns exec` makes /etc/netns/<name>/resolv.conf the namespace's
  /etc/resolv.conf. ours says `options use-vc`, so glibc asks dns over tcp.
  the relay answers those itself with dns-over-https through the app's
  proxy (many http proxies refuse port 53; seen for real). the relay
  doesn't do udp, so plain udp dns simply fails: no leak, but resolvers
  that ignore use-vc won't resolve.
- if the relay or tun2socks stops, the app has no route out at all.

needs root. the app itself runs as the real user (SUDO_UID/SUDO_GID).
"""

from __future__ import annotations

import asyncio
import os
import pwd
import shutil
import subprocess
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

TUN = "smbk0"
TUN_ADDR = "198.18.0.1/15"
TUN_GW = "198.18.0.1"
DNS_SERVER = "1.1.1.1"
NETNS_ETC = Path("/etc/netns")

# env passed to the app so gui apps find the user's display and session
USER_ENV = [
    "DISPLAY", "WAYLAND_DISPLAY", "XAUTHORITY", "XDG_RUNTIME_DIR", "XDG_SESSION_TYPE",
    "XDG_CURRENT_DESKTOP", "DBUS_SESSION_BUS_ADDRESS", "PULSE_SERVER", "LANG", "LC_ALL",
    "TERM", "COLORTERM", "PATH",
]


class ForceError(RuntimeError):
    pass


def find_tun2socks(which=shutil.which) -> str | None:
    return which("tun2socks")


TUN2SOCKS_HELP = (
    "force mode needs the tun2socks binary: download tun2socks-linux-amd64.zip from "
    "github.com/xjasonlyu/tun2socks/releases, unzip it and put tun2socks in your PATH"
)


@dataclass
class RealUser:
    uid: int
    gid: int
    name: str
    home: str
    env: dict[str, str] = field(default_factory=dict)


def real_user(environ=os.environ, getpwuid=pwd.getpwuid) -> RealUser:
    """who ran sudo. without sudo, the current user."""
    uid = int(environ.get("SUDO_UID", os.getuid()))
    gid = int(environ.get("SUDO_GID", os.getgid()))
    pw = getpwuid(uid)
    env = {k: environ[k] for k in USER_ENV if k in environ}
    env.update(HOME=pw.pw_dir, USER=pw.pw_name, LOGNAME=pw.pw_name)
    if "XDG_RUNTIME_DIR" not in env:
        env["XDG_RUNTIME_DIR"] = f"/run/user/{uid}"  # sudo usually drops it
    if "DBUS_SESSION_BUS_ADDRESS" not in env:
        env["DBUS_SESSION_BUS_ADDRESS"] = f"unix:path=/run/user/{uid}/bus"
    return RealUser(uid, gid, pw.pw_name, pw.pw_dir, env)


def subnet(index: int) -> tuple[str, str]:
    """(host end, namespace end) of a /30 in 10.214.0.0/16, one per app."""
    if not 0 <= index < 16384:
        raise ValueError("too many force-mode apps")
    third, fourth = divmod(index * 4, 256)
    return f"10.214.{third}.{fourth + 1}", f"10.214.{third}.{fourth + 2}"


Runner = Callable[[list[str]], None]


def run(cmd: list[str]) -> None:
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise ForceError(f"{' '.join(cmd)} failed: {r.stderr.strip() or r.returncode}")


@dataclass
class ForceNet:
    """one app's namespace. `setup()` then `start_tun2socks()`, `teardown()` at the end."""

    index: int
    runner: Runner = run
    etc: Path = NETNS_ETC
    name: str = ""
    host_ip: str = ""
    ns_ip: str = ""
    tun2socks: asyncio.subprocess.Process | None = None

    def __post_init__(self) -> None:
        self.name = self.name or f"smbk{self.index}"
        self.host_ip, self.ns_ip = subnet(self.index)

    @property
    def veth_host(self) -> str:
        return f"vh-{self.name}"

    @property
    def veth_ns(self) -> str:
        return f"vn-{self.name}"

    def setup_commands(self) -> list[list[str]]:
        ns, vh, vn = self.name, self.veth_host, self.veth_ns
        return [
            ["ip", "netns", "add", ns],
            ["ip", "link", "add", vh, "type", "veth", "peer", "name", vn],
            ["ip", "link", "set", vn, "netns", ns],
            ["ip", "addr", "add", f"{self.host_ip}/30", "dev", vh],
            ["ip", "link", "set", vh, "up"],
            ["ip", "-n", ns, "link", "set", "lo", "up"],
            ["ip", "-n", ns, "addr", "add", f"{self.ns_ip}/30", "dev", vn],
            ["ip", "-n", ns, "link", "set", vn, "up"],
            ["ip", "-n", ns, "tuntap", "add", "mode", "tun", "dev", TUN],
            ["ip", "-n", ns, "addr", "add", TUN_ADDR, "dev", TUN],
            ["ip", "-n", ns, "link", "set", "dev", TUN, "up"],
            # everything except the relay's /30 goes into the tun device
            ["ip", "-n", ns, "route", "add", "default", "via", TUN_GW, "dev", TUN],
        ]

    def resolv_conf(self) -> str:
        return f"nameserver {DNS_SERVER}\noptions use-vc\n"

    def setup(self) -> None:
        try:
            for cmd in self.setup_commands():
                self.runner(cmd)
            d = self.etc / self.name
            d.mkdir(parents=True, exist_ok=True)
            (d / "resolv.conf").write_text(self.resolv_conf())
        except BaseException:
            self.teardown_sync()
            raise

    def tun2socks_command(self, binary: str, relay_port: int) -> list[str]:
        return ["ip", "netns", "exec", self.name, binary,
                "--device", TUN, "--proxy", f"socks5://{self.host_ip}:{relay_port}"]

    async def start_tun2socks(self, binary: str, relay_port: int) -> None:
        self.tun2socks = await asyncio.create_subprocess_exec(
            *self.tun2socks_command(binary, relay_port),
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE, start_new_session=True,
        )
        await asyncio.sleep(0.5)
        if self.tun2socks.returncode is not None:
            err = (await self.tun2socks.stderr.read()).decode(errors="replace").strip()
            raise ForceError(f"tun2socks stopped right away: {err or self.tun2socks.returncode}")

    def app_command(self, argv: list[str], user: RealUser) -> list[str]:
        """run argv inside the namespace, as the real user, with their env."""
        env = [f"{k}={v}" for k, v in sorted(user.env.items())]
        return [
            "ip", "netns", "exec", self.name,
            "setpriv", f"--reuid={user.uid}", f"--regid={user.gid}", "--init-groups",
            "--", "env", "-i", *env, *argv,
        ]

    def teardown_sync(self) -> None:
        """undo everything; safe to call twice or after a half-done setup."""
        if self.tun2socks is not None and self.tun2socks.returncode is None:
            try:
                self.tun2socks.terminate()
            except ProcessLookupError:
                pass
        for cmd in (["ip", "netns", "del", self.name], ["ip", "link", "del", self.veth_host]):
            try:
                self.runner(cmd)  # deleting the namespace also removes the tun and the veth pair
            except ForceError:
                pass
        shutil.rmtree(self.etc / self.name, ignore_errors=True)

    async def teardown(self) -> None:
        if self.tun2socks is not None and self.tun2socks.returncode is None:
            self.tun2socks.terminate()
            try:
                await asyncio.wait_for(self.tun2socks.wait(), 3)
            except asyncio.TimeoutError:
                self.tun2socks.kill()
        await asyncio.to_thread(self.teardown_sync)
