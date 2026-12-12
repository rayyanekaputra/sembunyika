# sembunyika plan

final plan, written 2026-12-12. `AGENTS.md` has the design and the rules; this file has the order of work, the decisions so far and the tests for each milestone. nothing is built yet. each milestone starts only after the user says go.

## where we stopped (2026-12-12, evening)

- everything through milestone 8 is built and committed, 133 tests pass.
- force mode was verified by the user as root with curl (exit ip = proxy ip, dns via doh).
- since then (same day):
  - `y` copy: warns when no clipboard tool copied (osc 52 only); health box has a `clipboard` check. `wl-clipboard` is an approved system dependency.
  - proxies tab: detail panel beside the list (layout c): url, country, latency bar, exit ip, status + full error, used by. hidden below 130 columns (then the error is inline again).
  - `SEMBUNYIKA_HIDE_IP=1` hides the real ip on screen (health box, leaking proxies' exit ip). notices show `~/` instead of the home path.
  - `demo/`: three vhs tapes (overview, copy, launch curl), each under 15s, plus their gifs, used in the readme.
  - readme rewritten: casual lowercase, danger warning (public proxies, burner use only), install split by uv / apt / manual tun2socks.
- next time: the three force-mode checks in `AGENTS.md` → backlog (go tool, snap firefox, host routes). still unverified: the binary name inside `tun2socks-linux-amd64.zip` used in the readme.
- run tests: `uv run python -m unittest discover -s tests -t .`. render demos: `vhs demo/1-overview.tape` (needs internet).

## progress (2026-12-12)

| milestone | state |
|---|---|
| 1. feed + tester | **done**. country codes come from proxyscrape's json format. tests run over https, and http proxies get a plain-http leak check (catches x-forwarded-for) |
| 2. relay + browser mode | **done**. one relay port per app (that's how the relay knows the app). verified in snap firefox and chrome: exit ip = proxy ip, dns resolved on the proxy |
| 3. per-app proxies + kill switch | **done**. 3 failures in a row → re-test → block or fail over |
| 4. force mode | **done**. netns + veth + tun + `tun2socks` v2.7.0. verified as root with curl: exit ip = proxy ip, dns via doh through the proxy. still to try: a go tool, snap firefox |
| 5. preload mode | **done**. own `LD_PRELOAD` library (built with gcc on first use). verified: curl, python. go programs bypass libc, so they're detected and refused |
| 6. cli mode | **done**. `run` picks browser / preload / force automatically, `--inspect` for https |
| 7. custom endpoints | moved to the backlog |
| 8. https inspection | **done**. in-process mitmproxy between relay and proxy. verified: curl, python, chrome. firefox needs `libnss3-tools` (certutil) |
| 9. nuitka build | moved to the backlog |

## decisions so far

- proxies and apps are **separate tabs**.
- layout (fills the whole terminal, like logski):
  - left column: the cat from `ascii.txt`, then the description (dim italic, left aligned), then the credits and `proxies from proxyscrape.com`. no "do it here easily." line.
  - right column: the **health box** (one check per row, always shown in full), then the tabs, the filter row and the proxy list, which takes all the height that's left and scrolls.
  - the title bar shows only `sembunyika` (later also `● relay :1080` on the right).
  - key hints go in the bottom border.
- **auto mode** is the default for `run` and the launch dialog, and the user can always override it:
  - root available: **force** for everything. browsers also get their temporary profile.
  - no root:
    - browsers get **browser** mode
    - dynamically linked programs and scripts get **preload**
    - static programs are **refused**, with an explanation
  - the picked mode and the reason are always shown, e.g. `auto: preload (python3 is dynamically linked)`.
- **auto proxy** is the default: the fastest alive proxy that doesn't leak the real ip. `--proxy`, `--protocol` and `--country` narrow it down.

```
┌─ sembunyika ───────────────────────────────────────────────────────────────────────────┐
│                                                                                        │
│      /\_____/\         ┌─ health ─────────────────────────┐                            │
│     /  o   o  \        │ ✗ not root        force off      │                            │
│    ( ==  ^  == )       │ ✗ tun             /dev/net/tun   │                            │
│     )         (        │ ✓ ip              iproute2       │                            │
│    (           )       │ ✓ proxyscrape     reachable      │                            │
│   ( (  )   (  ) )      │ ○ relay           not running    │                            │
│  (__(__)___(__)__)     │ ✓ browsers        firefox, brave │                            │
│                        │ ● real ip         36.x.x.x       │                            │
│  mean `hide me` in     └──────────────────────────────────┘                            │
│  makassar-bahasa                                                                       │
│  dialect.              [ proxies ]   apps                                              │
│                                                                                        │
│  created by            all · http · socks4 · socks5   country any   227 alive · 2m ago │
│  rayyanekaputra                                                                        │
│  and opus 5.5          ▸ socks5  128.199.202.122:1080   sg   394ms  ● alive            │
│                          http    103.65.237.92:5678     id   335ms  ● alive            │
│  proxies from            http    190.61.88.147:8080     co   640ms  ! leaks ip         │
│  proxyscrape.com         socks4  68.1.210.189:4145      us     ─    ○ dead             │
└─ ↑↓ move  y copy  t test  / filter  p protocol  r refresh  tab apps  q quit ───────────┘
```

## tooling (uv for everything)

```
uv init --package --name sembunyika    # src/ layout, same as logski
uv add textual                         # the only runtime dependency
uv add --dev nuitka patchelf           # build only (milestone 9)
uv run sembunyika                      # run the tui
uv run python -m unittest discover -s tests -v   # all tests
uv run scripts/build.sh                # single binary (milestone 9)
```

- `pyproject.toml` copies logski's: `uv_build` backend, `requires-python = ">=3.12"`, `[project.scripts] sembunyika = "sembunyika.__main__:main"`.
- `uv.lock` is committed.
- `git init` happens before milestone 1. each milestone and each fix gets its own commit.

## testing approach

- stdlib `unittest` only. tests live in `tests/test_<module>.py`.
- **unit tests never touch the internet.** network code is tested against small fake servers that run inside the test on `127.0.0.1`:
  - a fake socks5, socks4 and http proxy
  - a fake "what is my ip" server
  - a fake proxyscrape endpoint
- textual screens are tested with textual's built-in `App.run_test()` pilot (part of textual, not a new dependency): press keys, check what's on screen.
- **real checks are done by hand** after each milestone, listed below, because leaks have to be verified for real.

## milestones

### 1. feed + tester

build:
- `pyproject.toml` and the `src/sembunyika/` skeleton
- `feed.py`, `upstream.py` (asyncio port of the prototype), `tester.py`, `health.py`
- `app.py` and `widgets/` with the layout above. the apps tab is a placeholder for now.
- the 3-minute refresh, filters by protocol and country, `y` copy menu, `t` test one proxy, `r` refresh

to check first: does proxyscrape's free api offer a json format with countries? read their docs. if it doesn't, the country column shows `─` for now.

tests:
- `test_feed`:
  - parses `protocol://ip:port` lines, skips blank and junk lines
  - removes duplicates
  - for lines with no protocol, uses the endpoint's protocol
  - filters by protocol and country
  - ranks alive proxies by latency, then testing, then dead
- `test_upstream`:
  - socks5 handshake bytes match rfc 1928, with and without auth (rfc 1929)
  - socks4a request bytes are right
  - http absolute-url request is right
  - errors are reported for refused, timed-out and rejected connections
- `test_tester`:
  - exit ip and latency come back through each fake proxy type
  - a `Transfer-Encoding: chunked` body is decoded
  - a non-ip body is marked bad
  - exit ip == real ip is flagged as a leak
  - the timeout marks the proxy dead
- `test_health`: root detection, tun and `ip` checks (with the paths faked), endpoint reachable or not
- `test_app` (pilot):
  - the layout renders
  - `↑↓` moves the selection
  - `y` opens the copy menu with 3 formats
  - `/` filters
  - `tab` switches tabs
  - the art hides on a tiny terminal

by hand:
- `uv run sembunyika`: the list fills live, fastest first, the health box is correct
- copy a proxy with `y`, then `curl -x <pasted> https://api.ipify.org` prints the proxy's exit ip, not the real ip

### 2. relay + browser mode

build:
- `relay.py`: a socks5 server on `127.0.0.1`, an auto-picked free port shown in the title bar, forwarding through `upstream.py`
- `launch.py`: browser mode for firefox (temporary profile with proxy prefs and `socks_remote_dns`) and chromium-family browsers (`--proxy-server`, temporary `--user-data-dir`), with temporary profiles under `$HOME` for snap
- the live log screen, the apps tab listing running apps, and `a` to launch

tests:
- `test_relay`:
  - accepts a socks5 connect by domain, ipv4 and ipv6
  - forwards bytes both ways through a fake upstream
  - records host, port, bytes and duration
  - closes cleanly when either side closes
- `test_launch`:
  - builds the right firefox prefs file and chromium arguments
  - puts the profile under `$HOME`
  - finds browsers (with snap and flatpak paths faked)
  - cleans up the temporary profile on exit
- `test_app`: the live log adds rows, `space` pauses, `/` filters

by hand:
- launch firefox: `https://api.ipify.org` shows the proxy ip
- a dns leak test site shows no isp dns servers
- connections show up in the live log

### 3. per-app proxies + kill switch

build:
- an app → proxy map in the relay
- a kill switch: block that app's traffic, show a `blocked` row and the `! proxy dead` notice
- failover per app or globally, with `f` to fail over now, and the switch logged

tests:
- `test_relay`:
  - two apps get two different upstreams at the same time
  - when the upstream dies, new connections are blocked and never go direct
  - failover picks the next proxy matching the same filters and logs it

by hand:
- firefox and chromium on two proxies show two different ips
- stop the proxy (use a local one to control it): pages fail and the warning appears
- turn on failover: it switches and keeps working

### 4. force mode

needs from the user first: tun2socks, an existing binary (recommended) or our own.

build:
- `netns.py`: a namespace, a tun device, a route into the relay, namespace-local dns that goes through the relay
- launch as the real user (`SUDO_UID`/`SUDO_GID`, `HOME`, display and wayland/x11 env)
- the "force mode needs root" popup
- auto rule: root available → force

tests:
- `test_netns`:
  - builds the right `ip` commands (run through a fake runner, no root)
  - builds the real user's env from the `SUDO_*` variables
  - cleanup removes the namespace even after an error
- `test_launch`: the auto pick under root chooses force; without root it falls back with a message

by hand, under `sudo`:
- `curl https://api.ipify.org` in force mode shows the proxy ip
- `ps` shows the app running as you, not root
- stopping the relay leaves the app with no internet at all
- a static go binary is also proxied

### 5. preload mode

build:
- `LD_PRELOAD` hooking `connect()`, or `proxychains4` if it's installed. which one is decided at plan time and asked first: a hook library means a small C file built at install, which is a build-tool question.
- auto rule: dynamic elf or script → preload, static → refuse without root
- the elf check reads the program header for an interpreter

tests:
- `test_elf`:
  - spots dynamic programs (`/usr/bin/python3`) and static programs (a tiny static test file)
  - follows `#!` scripts to their interpreter
  - says "not a program" for text files
- `test_launch`: the auto pick for each case, and that the manual override wins

by hand:
- `sembunyika run -- python3 iloveyou.py` picks preload, the script's requests show up in the live log, and `api.ipify.org` from inside it shows the proxy ip

### 6. cli mode

build: `__main__.py` subcommands `fetch`, `test` and `run`, with the same auto defaults.

tests:
- `test_cli`:
  - argument parsing
  - `fetch -o file` writes working proxies
  - `test` reads arguments and files
  - `run` builds the right launch (no real launch)
  - exit codes

by hand: `uv run sembunyika fetch --protocol socks5`, `uv run sembunyika run -- curl https://api.ipify.org`

### 7. proxyscrape paid + custom endpoints

needs first: proxyscrape's paid api format, read from their docs, not guessed.

build: an api key setting (masked `ps_…a1b2`, never logged), custom endpoint urls, the protocol picker for lines with no protocol.

tests:
- `test_feed`:
  - masks keys and never prints the full key (checked in log output too)
  - parses custom endpoints
  - applies the picked protocol to lines without one

by hand: add a custom endpoint url, see its proxies listed

### 8. https inspection (opt-in)

needs from the user first: ok to depend on `mitmproxy`?

build:
- a ca under `~/.local/share/sembunyika/`
- the ca goes into temporary browser profiles, and into `SSL_CERT_FILE` / `REQUESTS_CA_BUNDLE` / `NODE_EXTRA_CA_CERTS` for cli tools
- decrypted requests in the live log, and pinned apps clearly shown as refusing

tests:
- the ca is created once and reused
- the env vars and profile entries are set
- the ca is never written outside sembunyika's folders

by hand: inspect firefox on an https site, then confirm a pinned app shows as refusing

### 9. nuitka build

build: `scripts/build.sh` copied from logski, `uv run` with nuitka from the dev group.

tests: the build script runs, and `./dist/sembunyika --help` works on a clean ubuntu 26.04.

## still open

nothing waiting on a decision. open items are in the backlog in `AGENTS.md`.
