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
def firefox_prefs(port: int, host: str = "127.0.0.1") -> dict[str, object]:
    """user.js prefs. names from firefox's about:config / all.js."""
    return {
        # manual proxy, socks5 to the relay, dns resolved on the proxy side
        "network.proxy.type": 1,
        "network.proxy.socks": host,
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


def firefox_user_js(port: int, host: str = "127.0.0.1") -> str:
    def value(v):
        if isinstance(v, bool):
            return "true" if v else "false"
        if isinstance(v, int):
            return str(v)
        return '"' + str(v).replace("\\", "\\\\").replace('"', '\\"') + '"'

    return "".join(f'user_pref("{k}", {value(v)});\n' for k, v in firefox_prefs(port, host).items())


def firefox_args(profile: Path, url: str) -> list[str]:
    return ["--no-remote", "--new-instance", "--profile", str(profile), url]


# ── chromium family ──
def chromium_args(port: int, profile: Path, url: str, host: str = "127.0.0.1") -> list[str]:
    return [
        f"--proxy-server=socks5://{host}:{port}",
        # from chromium's socks proxy docs: stop the local resolver from being
        # used at all (prefetch etc.), names then only resolve on the proxy
        f"--host-resolver-rules=MAP * ~NOTFOUND , EXCLUDE {host}",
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
    browser: Browser | None  # None for a command (preload / force)
    profile: Path | None  # temporary browser profile, deleted on cleanup
    process: asyncio.subprocess.Process | None = None
    argv: list[str] = field(default_factory=list)
    log: Path | None = None  # where a command's output goes (tui)

    def cleanup(self) -> None:
        if self.profile is not None:
            shutil.rmtree(self.profile, ignore_errors=True)


def prepare(b: Browser, port: int, url: str = START_URL, home: str | None = None,
            host: str = "127.0.0.1", owner: tuple[int, int] | None = None,
            inspect_ca: Path | None = None) -> Launched:
    """make the temporary profile and the command line (doesn't start anything).
    under sudo, `home` is the real user's home and `owner` their (uid, gid), so
    the browser (running as them) can use the profile."""
    parent = profile_parent(b, home)
    parent.mkdir(parents=True, exist_ok=True)
    profile = Path(tempfile.mkdtemp(prefix=f"{b.name}-", dir=parent))
    if b.kind == "firefox":
        (profile / "user.js").write_text(firefox_user_js(port, host))
        argv = b.exe + firefox_args(profile, url)
    else:
        argv = b.exe + chromium_args(port, profile, url, host)
    if inspect_ca is not None:
        from . import inspect_tls

        if b.kind == "firefox":
            try:
                inspect_tls.firefox_trust(profile, inspect_ca)
            except inspect_tls.InspectError:
                shutil.rmtree(profile, ignore_errors=True)
                raise
        else:
            argv[len(b.exe):len(b.exe)] = inspect_tls.chromium_flags(inspect_ca)
    if owner is not None:
        chown_tree(parent, profile, *owner)
    return Launched(b, profile, argv=argv)


def chown_tree(parent: Path, profile: Path, uid: int, gid: int) -> None:
    """give the profile (and folders we created above it) to the real user."""
    for path in [*profile.rglob("*"), profile]:
        os.chown(path, uid, gid)
    home = Path(os.path.expanduser(f"~{os.environ.get('SUDO_USER', '')}"))
    p = parent
    while p != home and home in p.parents and p.stat().st_uid == 0:
        os.chown(p, uid, gid)
        p = p.parent


async def start(launched: Launched) -> Launched:
    launched.process = await asyncio.create_subprocess_exec(
        *launched.argv,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
        start_new_session=True,  # ctrl+c in the tui doesn't hit the browser
    )
    return launched


# ── preload mode ──
PRELOAD_ENV = "SEMBUNYIKA_RELAY"


class PreloadError(RuntimeError):
    pass


def preload_library(cache: str | None = None, cc: str | None = None) -> Path:
    """build libsembunyika.so from assets/preload.c once, then reuse it.

    the file name carries a hash of the source, so an updated source builds
    a new library instead of using a stale one.
    """
    import hashlib
    import subprocess
    from importlib.resources import files

    source = files("sembunyika").joinpath("assets/preload.c").read_bytes()
    digest = hashlib.sha256(source).hexdigest()[:12]
    out_dir = Path(cache or os.path.expanduser("~/.cache/sembunyika"))
    lib = out_dir / f"libsembunyika-{digest}.so"
    if lib.exists():
        return lib
    compiler = cc or shutil.which("cc") or shutil.which("gcc")
    if not compiler:
        raise PreloadError("preload mode needs a c compiler once: sudo apt install gcc")
    out_dir.mkdir(parents=True, exist_ok=True)
    src = out_dir / f"preload-{digest}.c"
    src.write_bytes(source)
    tmp = lib.with_suffix(".tmp")
    r = subprocess.run(
        [compiler, "-shared", "-fPIC", "-O2", "-Wall", "-o", str(tmp), str(src), "-ldl", "-lpthread"],
        capture_output=True, text=True,
    )
    src.unlink(missing_ok=True)
    if r.returncode != 0:
        tmp.unlink(missing_ok=True)
        raise PreloadError(f"building the preload library failed:\n{r.stderr.strip()}")
    tmp.rename(lib)  # rename is atomic: no half-written library is ever used
    return lib


def preload_env(lib: Path, port: int, base: dict[str, str] | None = None) -> dict[str, str]:
    env = dict(os.environ if base is None else base)
    old = env.get("LD_PRELOAD", "")
    env["LD_PRELOAD"] = f"{lib} {old}".strip()
    env[PRELOAD_ENV] = str(port)
    return env


async def start_preload(argv: list[str], lib: Path, port: int, stdio_inherit: bool = True,
                        log_path: Path | None = None, extra_env: dict[str, str] | None = None):
    """run a program with the preload library pointed at its relay port."""
    if stdio_inherit:
        out = err = None
        stdin = None
    else:
        log_path = log_path or Path(os.path.expanduser("~/.cache/sembunyika/logs/app.log"))
        log_path.parent.mkdir(parents=True, exist_ok=True)
        out = err = open(log_path, "ab")
        stdin = asyncio.subprocess.DEVNULL
    try:
        return await asyncio.create_subprocess_exec(
            *argv, env={**preload_env(lib, port), **(extra_env or {})}, stdin=stdin, stdout=out, stderr=err,
            start_new_session=not stdio_inherit,
        )
    finally:
        if out is not None:
            out.close()


# ── auto mode ──
MODES = ("auto", "browser", "preload", "force")


def browser_for(command: str) -> str | None:
    """the browser name for a command like `firefox` or `/usr/bin/google-chrome`."""
    base = os.path.basename(command)
    for name, exes in BROWSERS.items():
        if base == name or base in exes:
            return name
    return None


@dataclass
class Choice:
    mode: str | None  # None: can't run it this way
    reason: str


def pick_mode(command: str, wanted: str = "auto", root: bool | None = None, inspect=None) -> Choice:
    """the rules from PLAN.md:
    root → force for everything (browsers keep their temporary profile).
    no root → browser for browsers, preload for programs it can reach, refuse the rest.
    """
    from . import elf

    if root is None:
        root = os.geteuid() == 0
    name = os.path.basename(command)
    browser = browser_for(command)
    prog = (inspect or elf.inspect)(command)
    if prog.kind == "missing" and not browser:
        return Choice(None, f"{name} not found")

    if wanted == "browser":
        return Choice("browser", "chosen") if browser else Choice(
            None, f"browser mode only works for browsers ({', '.join(BROWSERS)})")
    if wanted == "preload":
        if prog.preloadable:
            return Choice("preload", "chosen")
        return Choice(None, f"preload can't reach {name}: {why_not_preload(prog)}")
    if wanted == "force":
        return Choice("force", "chosen") if root else Choice(None, NEEDS_ROOT)

    # auto
    if root:
        return Choice("force", "running as root, nothing can leak")
    if browser:
        return Choice("browser", f"{name} is a browser")
    if prog.preloadable:
        what = f"{os.path.basename(prog.script)} runs on {os.path.basename(prog.path)}, which" if prog.script else name
        return Choice("preload", f"{what} is dynamically linked")
    return Choice(None, f"preload can't reach {name}: {why_not_preload(prog)}. {NEEDS_ROOT}")


NEEDS_ROOT = "force mode can, but needs root: restart with sudo sembunyika"


def why_not_preload(prog) -> str:
    if prog.setuid:
        return "it's setuid, and the linker ignores LD_PRELOAD for those"
    return {
        "static": "it's statically linked",
        "go": "it's a go program (go skips libc, so the hook never sees its connections)",
        "not-a-program": "it's not a program",
        "missing": "not found",
    }.get(prog.kind, prog.kind)


# ── force mode ──
async def start_force(argv: list[str], net, user, stdio_inherit: bool = True, log_path: Path | None = None):
    """run argv inside the force-mode namespace `net` as the real `user`."""
    cmd = net.app_command(argv, user)
    if stdio_inherit:
        return await asyncio.create_subprocess_exec(*cmd)
    log_path = log_path or Path(user.home) / ".cache" / "sembunyika" / "logs" / "app.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with open(log_path, "ab") as out:
        return await asyncio.create_subprocess_exec(
            *cmd, stdin=asyncio.subprocess.DEVNULL, stdout=out, stderr=out, start_new_session=True)
