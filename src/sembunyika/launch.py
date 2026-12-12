"""launching apps so their traffic goes into the relay.

milestone 2: browser mode only. a browser gets a fresh temporary profile that
points it at its relay port, so it can't use the user's real profile,
cookies or proxy settings.
"""

from __future__ import annotations

import asyncio
import os
import shutil
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from .health import BROWSERS, FLATPAK_DIRS, FLATPAKS, SNAP_BIN

FIREFOX_FAMILY = {"firefox"}
CHROMIUM_FAMILY = {"chromium", "chrome", "brave", "vivaldi", "edge"}
START_URL = "https://api.ipify.org/"  # shows the exit ip right away


@dataclass
class Browser:
    name: str  # firefox, chrome, …
    exe: list[str]  # command to run (a flatpak is `flatpak run <id>`)
    kind: str  # firefox or chromium
    snap: bool = False
    flatpak: str | None = None


def find_browser(name: str, which=shutil.which, exists=os.path.exists) -> Browser | None:
    kind = "firefox" if name in FIREFOX_FAMILY else "chromium" if name in CHROMIUM_FAMILY else None
    if kind is None:
        return None
    for exe in BROWSERS.get(name, []):
        snap_path = f"{SNAP_BIN}/{exe}"
        if exists(snap_path):
            # ubuntu's /usr/bin/firefox is only a wrapper that runs the snap
            return Browser(name, [snap_path], kind, snap=True)
        path = which(exe)
        if path:
            return Browser(name, [path], kind)
    app_id = FLATPAKS.get(name)
    if app_id and which("flatpak"):
        for d in FLATPAK_DIRS:
            if exists(os.path.expanduser(f"{d}/{app_id}")):
                return Browser(name, ["flatpak", "run", app_id], kind, flatpak=app_id)
    return None


def profile_parent(b: Browser, home: str | None = None) -> Path:
    """where a temporary profile can live so the browser can actually read it.

    snaps can't see hidden folders in $HOME (like ~/.cache), but they can
    always use ~/snap/<name>/common. flatpaks can use ~/.var/app/<id>.
    """
    home_dir = Path(home or os.path.expanduser("~"))
    if b.snap:
        snap_name = Path(b.exe[0]).name
        return home_dir / "snap" / snap_name / "common" / "sembunyika"
    if b.flatpak:
        return home_dir / ".var" / "app" / b.flatpak / "sembunyika"
    return home_dir / ".cache" / "sembunyika" / "profiles"


# ── firefox ──
def firefox_prefs(port: int) -> dict[str, object]:
    """user.js prefs. names from firefox's about:config / all.js."""
    return {
        # manual proxy, socks5 to the relay, dns resolved on the proxy side
        "network.proxy.type": 1,
        "network.proxy.socks": "127.0.0.1",
        "network.proxy.socks_port": port,
        "network.proxy.socks_version": 5,
        "network.proxy.socks_remote_dns": True,
        "network.proxy.no_proxies_on": "",
        "network.proxy.failover_direct": False,
        # dns over https would bypass the proxy's dns: off (mode 5 = disabled)
        "network.trr.mode": 5,
        "network.dns.disablePrefetch": True,
        "network.prefetch-next": False,
        "network.predictor.enabled": False,
        # webrtc: only through the proxy (udp can't go through it, so it fails
        # instead of leaking the real ip)
        "media.peerconnection.ice.proxy_only": True,
        "media.peerconnection.ice.default_address_only": True,
        # quiet first run
        "browser.shell.checkDefaultBrowser": False,
        "browser.aboutwelcome.enabled": False,
        "datareporting.policy.dataSubmissionEnabled": False,
        "toolkit.telemetry.reportingpolicy.firstRun": False,
        "browser.startup.homepage_override.mstone": "ignore",
        "trailhead.firstrun.didSeeAboutWelcome": True,
    }


def firefox_user_js(port: int) -> str:
    def value(v):
        if isinstance(v, bool):
            return "true" if v else "false"
        if isinstance(v, int):
            return str(v)
        return '"' + str(v).replace("\\", "\\\\").replace('"', '\\"') + '"'

    return "".join(f'user_pref("{k}", {value(v)});\n' for k, v in firefox_prefs(port).items())


def firefox_args(profile: Path, url: str) -> list[str]:
    return ["--no-remote", "--new-instance", "--profile", str(profile), url]


# ── chromium family ──
def chromium_args(port: int, profile: Path, url: str) -> list[str]:
    return [
        f"--proxy-server=socks5://127.0.0.1:{port}",
        # from chromium's socks proxy docs: stop the local resolver from being
        # used at all (prefetch etc.), names then only resolve on the proxy
        "--host-resolver-rules=MAP * ~NOTFOUND , EXCLUDE 127.0.0.1",
        "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
        "--disable-quic",
        f"--user-data-dir={profile}",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-background-networking",
        "--new-window",
        url,
    ]


@dataclass
class Launched:
    browser: Browser
    profile: Path
    process: asyncio.subprocess.Process | None = None
    argv: list[str] = field(default_factory=list)

    def cleanup(self) -> None:
        shutil.rmtree(self.profile, ignore_errors=True)


def prepare(b: Browser, port: int, url: str = START_URL, home: str | None = None) -> Launched:
    """make the temporary profile and the command line (doesn't start anything)."""
    parent = profile_parent(b, home)
    parent.mkdir(parents=True, exist_ok=True)
    profile = Path(tempfile.mkdtemp(prefix=f"{b.name}-", dir=parent))
    if b.kind == "firefox":
        (profile / "user.js").write_text(firefox_user_js(port))
        argv = b.exe + firefox_args(profile, url)
    else:
        argv = b.exe + chromium_args(port, profile, url)
    return Launched(b, profile, argv=argv)


async def start(launched: Launched) -> Launched:
    launched.process = await asyncio.create_subprocess_exec(
        *launched.argv,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
        start_new_session=True,  # ctrl+c in the tui doesn't hit the browser
    )
    return launched
