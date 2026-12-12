"""health checks shown in the health box."""

from __future__ import annotations

import os
import shutil
from dataclasses import dataclass
from pathlib import Path

from . import feed, tester, upstream

# name on screen → executables to look for
BROWSERS = {
    "firefox": ["firefox", "firefox-esr"],
    "chromium": ["chromium", "chromium-browser"],
    "chrome": ["google-chrome", "google-chrome-stable"],
    "brave": ["brave-browser", "brave"],
    "vivaldi": ["vivaldi", "vivaldi-stable"],
    "edge": ["microsoft-edge", "microsoft-edge-stable"],
}
FLATPAKS = {
    "firefox": "org.mozilla.firefox",
    "chromium": "org.chromium.Chromium",
    "chrome": "com.google.Chrome",
    "brave": "com.brave.Browser",
}
FLATPAK_DIRS = ["/var/lib/flatpak/exports/bin", "~/.local/share/flatpak/exports/bin"]
SNAP_BIN = "/snap/bin"


@dataclass
class Check:
    name: str
    ok: bool | None  # None: still checking, or only informational
    detail: str = ""


def is_root() -> bool:
    return os.geteuid() == 0


def tun_present(path: str = "/dev/net/tun") -> bool:
    return Path(path).exists()


def ip_available() -> bool:
    return shutil.which("ip") is not None


def find_browsers(which=shutil.which, exists=os.path.exists) -> list[str]:
    """browser names found on PATH, as snaps or as flatpaks."""
    found = []
    for name, exes in BROWSERS.items():
        if any(which(e) for e in exes):
            found.append(name)
        elif any(exists(f"{SNAP_BIN}/{e}") for e in exes):
            found.append(name)
        elif name in FLATPAKS and any(
            exists(os.path.expanduser(f"{d}/{FLATPAKS[name]}")) for d in FLATPAK_DIRS
        ):
            found.append(name)
    return found


def clipboard_check(which=shutil.which) -> Check:
    from .widgets.copy_menu import clipboard_tool
    tool = clipboard_tool(which)
    return Check("clipboard", bool(tool), tool or "none (sudo apt install wl-clipboard)")


def local_checks() -> list[Check]:
    """checks that answer instantly (no network)."""
    root = is_root()
    browsers = find_browsers()
    return [
        Check("root", root, "force mode on" if root else "force off"),
        Check("tun", tun_present(), "/dev/net/tun"),
        Check("ip", ip_available(), "iproute2"),
        Check("browsers", bool(browsers), ", ".join(browsers) or "none found"),
        clipboard_check(),
    ]


async def endpoint_reachable(url: str = feed.PROXYSCRAPE, timeout: float = 10) -> Check:
    host = upstream.urlsplit(url).hostname or url
    name = "proxyscrape" if host == feed.PROXYSCRAPE_HOST else host
    try:
        r = await upstream.http_get(url.split("?")[0], timeout)
        return Check(name, True, "reachable" if r.status < 500 else f"answered {r.status}")
    except Exception as e:  # noqa: BLE001 - any failure means unreachable
        return Check(name, False, tester.describe(e))


def shown_real_ip(c: Check, env=os.environ) -> Check:
    """SEMBUNYIKA_HIDE_IP=1 hides the real ip on screen (for demos and
    screenshots). leak checks still use the real value."""
    if env.get("SEMBUNYIKA_HIDE_IP") == "1" and c.ok is not False:
        return Check(c.name, c.ok, "hidden")
    return c


async def real_ip_check() -> Check:
    try:
        return Check("real ip", None, await tester.real_ip())
    except Exception as e:  # noqa: BLE001
        return Check("real ip", False, tester.describe(e))
