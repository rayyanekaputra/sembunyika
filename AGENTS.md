# sembunyika

**sembunyika**: makassar-bahasa dialect for "hide me". pick an app, pick a proxy, and everything that app sends goes through it.

> this project is **python + textual**, same as `../logski`. the tui should look and feel like logski.

> **read `PLAN.md` first.** it has the final plan: decisions made since this file was written (tabs, layout, auto mode), milestone order and the tests for each milestone. where the two disagree, `PLAN.md` wins.

## what it is

an interactive terminal app (plus a cli mode) that launches apps, services, custom tools and especially browsers so that all their traffic goes through a proxy the user picks. each app can get its own proxy. every connection shows up in a live log, burp-style.

sembunyika never changes the system's global network settings. it only affects the apps it launches.

## features

1. **live proxy feed:** fetch proxies from an endpoint, test them in the background, show them ranked by speed with alive/dead status, refresh every few minutes.
2. **freedom:** filter by protocol (http, socks4, socks5) and country, pick any proxy, edit its properties, pin favorites, test one on demand.
3. **force apps through a proxy (the hard part):** launch an app so it can only reach the internet through sembunyika. different apps can use different proxies at the same time. a live log shows what each app opens.
4. **endpoints:** proxyscrape.com is the default, with credit shown in the ui. free api by default, paid api with an api key, plus custom endpoint urls.
5. **copy:** in interactive mode, move to a proxy with the keyboard and copy it in one key, for users who'd rather set the proxy up in an app themselves.

## how forcing works

every launched app talks to **one local relay inside sembunyika** (socks5 on `127.0.0.1`). the relay sends each connection to the proxy assigned to that app and records it for the live log.

three ways to get an app into the relay:

| mode | how | root | catches | misses |
|---|---|---|---|---|
| **browser** (default for browsers) | chromium: `--proxy-server=socks5://127.0.0.1:<port>` plus a temporary `--user-data-dir`. firefox: a temporary profile with proxy prefs, `network.proxy.socks_remote_dns = true` | no | all browser traffic, dns included | nothing the browser does |
| **preload** (fallback) | `LD_PRELOAD` library that hooks `connect()` (proxychains-style), or `proxychains4` if installed | no | most dynamically linked tools (curl, python, ssh) | static binaries (many go tools), udp, custom dns |
| **force** (C) | run the app in its own network namespace whose only route is a tun device leading into the relay | **yes** | everything: any binary, dns, no leaks possible | nothing. if the relay stops, the app has no internet |

- force mode is **opt-in**. sembunyika never asks for sudo by default. when the user picks force mode, explain why root is needed and tell them to restart with `sudo`.
- under sudo, launch the app itself as the real user (`SUDO_UID`/`SUDO_GID`), with their `HOME`, display and wayland/x11 env, so browsers don't run as root.
- decided: force mode uses the existing `tun2socks` binary (xjasonlyu/tun2socks, v2.7.0), installed by the user in /usr/local/bin.

## proxy failure

- **default: kill switch.** if an app's proxy dies, block that app's traffic and warn the user in the ui. never fall back to a direct connection.
- the user can switch an app (or globally) to **failover**: move to the next working proxy that matches the same filters, and log the switch.

## https inspection

- default live log: app, host, port, proxy used, bytes up and down, duration, status. no decryption.
- opt-in, per app: burp/mitmproxy-style decryption. sembunyika generates its own ca under `~/.local/share/sembunyika/`. browsers get it through their temporary profile, cli tools through `SSL_CERT_FILE` / `REQUESTS_CA_BUNDLE` / `NODE_EXTRA_CA_CERTS`. never install the ca system-wide.
- apps that pin certificates will refuse to connect. show that clearly, don't hide it.
- decided: `mitmproxy` is a dependency (in-process, between the relay and the app's proxy).

## proxyscrape

- free endpoint (default, no key):
  `https://api.proxyscrape.com/v4/free-proxy-list/get?request=display_proxies&proxy_format=protocolipport&format=text`
  - returns one `protocol://ip:port` per line. `&protocol=http|socks4|socks5` filters it (verified 2026-12-12).
- paid: the user enters an api key. the exact paid api format is **unknown**: check proxyscrape's docs before building it, don't guess.
- credit proxyscrape.com in the picker/feed (e.g. dim `proxies from proxyscrape.com`).
- custom endpoints: any url that returns one proxy per line. if a line has no protocol, the user picks one for that endpoint.
- never print or log api keys. mask them in the ui (`ps_…a1b2`).

## health check

shown at the top of the main screen, like a status bar, and in full with a key (e.g. `!`):

- running as root or not (force mode available or not)
- `/dev/net/tun` present, `ip` (iproute2) available
- proxyscrape (or the custom endpoint) reachable
- relay listening, its port
- browsers found (firefox, chromium, google-chrome, brave…), including snap/flatpak versions
- the user's real public ip, so they can compare it with each proxy's exit ip

## stack

- python 3.12+, managed with **uv**
- **textual** for the interface
- **nuitka** for a single linux binary (same build setup as logski)
- relay and proxy tester: stdlib `asyncio` sockets, no `requests`
- target: **ubuntu** (26.04 tested) only for now
- tests: stdlib `unittest`, no pytest
- runtime dependencies: textual and mitmproxy (both approved). anything else needs the user's ok first.
- system dependency: `wl-clipboard` (approved) for `y` copy on wayland, since gnome terminal/ptyxis ignore osc 52. `xclip`/`xsel` also work on x11. the health box shows a clipboard check.
- preload mode builds `assets/preload.c` with gcc on first use (cached in ~/.cache/sembunyika).

## naming

- the ui says **protocol**, never "scheme". `socks5://1.2.3.4:1080` is "protocol, ip, port".

## style rules

follow logski's:

- all ui text, docs and comments are lowercase.
- key hints spell out the key, in **bold**: `ctrl+r`, `esc`, `tab`, `space`, `enter`. never `^r`.
- emphasis comes from color and weight, not capitals: bold for titles, focus, the selected row and keys; dim for timestamps, counters and unfocused panels; italic for hints.
- status colors: green alive, red dead or blocked, amber testing or warning, dim unknown.
- footers only list keys that already work.
- same layout as logski: a box filling the terminal, title bar with name and description, ascii art on the left (the user will supply it), list on the right, credits under the art, key hints in the bottom border. small terminals hide the art.
- credits line: "created by rayyanekaputra and opus 5.5".

## screens (draft)

### 1. main

```
┌─ sembunyika ── mean `hide me` in makassar-bahasa dialect. ── ● relay :1080 ──┐
│  ✓ root  ✓ tun  ✓ proxyscrape  real ip 36.x.x.x                              │
│                                                                              │
│  <ascii art>     proxies                       227 alive · 488 · 2m ago      │
│                  ▸ socks5  128.199.202.122:1080  sg   394ms  ● alive         │
│                    http    103.65.237.92:5678    id   335ms  ● alive         │
│                    socks4  68.1.210.189:4145     us     ─    ○ dead          │
│                                                                              │
│                  apps                                                        │
│                    firefox   → socks5 128.199.202.122  force  ● 12 conns     │
│                    curl      → http 103.65.237.92      preload               │
│                                                                              │
│  do it here easily.                                                          │
│  created by rayyanekaputra and opus 5.5                                      │
│  proxies from proxyscrape.com                                                │
└─ ↑↓ move  enter use  y copy  t test  / filter  a add app  q quit ────────────┘
```

### 2. live log (per app or all apps)

```
┌─ firefox ● live ── socks5 128.199.202.122:1080 ── kill switch ───────────────┐
│ 14:02:11  firefox  youtube.com:443          ↑ 12 KB   ↓ 340 KB   2.1s  ok    │
│ 14:02:12  firefox  i.ytimg.com:443          ↑ 3 KB    ↓ 88 KB    0.4s  ok    │
│ 14:02:15  firefox  telemetry.mozilla.org    blocked: proxy dead              │
└─ space pause  / filter  esc back ────────────────────────────────────────────┘
```

### 3. launch an app (`a`)

```
┌ launch an app ───────────────────────────────────────────┐
│                                                          │
│  app      [ firefox                          ▾ ]         │
│  proxy    socks5 128.199.202.122:1080  sg  394ms         │
│                                                          │
│  mode     ▸ browser   temporary profile, no root         │
│             preload   for cli tools, no root             │
│             force     catches everything, needs sudo     │
│                                                          │
│  if the proxy dies  ▸ block + warn    failover           │
│                                                          │
└─────────────────────────────────── enter launch  esc back ┘
```

### 4. force mode without root

```
┌ ! force mode needs root ─────────────────────────────────┐
│                                                          │
│ force mode puts the app in its own network, where the    │
│ only way out is through sembunyika. nothing can leak,    │
│ not even dns. making that network needs root.            │
│                                                          │
│ restart with:                                            │
│   sudo sembunyika                                        │
│                                                          │
│ apps still run as you, not as root.                      │
└─────────────────────────────────────────────── esc close ┘
```

- title and border amber, bold, like logski's kernel popup. the command bold, accent color.

### 5. copy menu (`y` on a proxy)

```
  copy as   ▸ socks5://128.199.202.122:1080
              128.199.202.122:1080
              socks5 128.199.202.122 1080    (proxychains line)
```

### notes on the drafts

- the main screen's health line shows `✗ not root (force off)` when not under sudo.
- proxies whose exit ip equals the real ip are flagged `! leaks ip` (amber).
- in the live log, when an app's proxy dies: a `blocked` row with a hint line under it, and a bottom notice `! proxy dead · press f to fail over to the next one`.
- the cat in the drafts is logski's art as a stand-in; the user will supply sembunyika's own.

## open questions

all answered, see `PLAN.md` ("decisions so far"). paid proxyscrape api and custom endpoints are in the backlog.

## cli mode

the same features without the tui. draft:

```
sembunyika                                         # interactive
sembunyika fetch [--protocol socks5] [-o file]     # fetch + test, print working proxies
sembunyika test <proxy|file>...                    # test given proxies
sembunyika run [--proxy P|--fastest] [--mode browser|preload|force] -- <cmd> [args]
```

## layout

```
pyproject.toml          uv project (textual, mitmproxy)
src/sembunyika/
  __main__.py   entry: no args → tui, else cli
  cli.py        fetch / test / run
  app.py        textual app, screens, keybindings
  feed.py       proxyscrape json/text, proxy list, filters, ranking
  tester.py     exit ip, latency, leak checks (https + plain-http x-forwarded-for)
  upstream.py   http / socks4 / socks5 client side, tiny http client
  relay.py      per-app socks5 listeners, kill switch, failover, port-80 fallback,
                doh for force-mode dns, http entry for inspection
  launch.py     browsers (temp profiles), preload library, auto mode (pick_mode)
  elf.py        dynamic / static / go / setuid detection
  netns.py      force mode: netns + veth + tun + tun2socks, real user env
  force.py      force mode start/stop (cli + tui)
  inspect_tls.py  https inspection with mitmproxy, our ca
  health.py     health box checks
  assets/       cat.txt (art), preload.c
  widgets/      side, health box, proxy list + detail panel, apps list, launch dialog,
                live log, copy menu, popups
tests/          unittest, fake servers on 127.0.0.1 (no internet)
demo/           vhs tapes + gifs for the readme (run with SEMBUNYIKA_HIDE_IP=1)
```

`proxy_tester.py` in the repo root was the prototype; it's no longer used.

## milestones

status lives in `PLAN.md` (progress table): 1, 2, 3, 4, 5, 6 and 8 are done; 7 and 9 are in the backlog.

## working rules

- **don't implement anything until the user explicitly says go.** plan each milestone and wait for go.
- explain python, textual, asyncio and networking ideas briefly as they come up, like a mentor.
- ask before adding any dependency other than textual.
- keep changes small; ask before large refactors.
- for every change, say how to test it by hand (which command, which app to launch, what ip to expect).
- verify leaks for real: check the exit ip and dns from inside the launched app, don't assume.
- don't make up api formats or protocol details: check docs or rfcs (socks5: rfc 1928, auth: rfc 1929) and say when something is a guess.
- commit each milestone and each fix once the folder is a git repo.
- before saying something works, run it: unit tests, plus the real app.

## known gotchas

- `ping` never works through a proxy: icmp isn't tcp, and ping is a capability binary so `LD_PRELOAD` is ignored. users should test with curl or the `t` key.
- after a launch the tui jumps to the apps tab by itself; demo tapes must not press `tab` there.
- never show the user's real ip or home path in demos or commits: use `SEMBUNYIKA_HIDE_IP=1`, and `tilde()` for paths in notices.

- free proxies are often dead, slow, transparent (leak your real ip) or tampering. compare each exit ip with the real ip and flag leaks.
- some http proxies answer with chunked bodies; the tester must handle `Transfer-Encoding: chunked`.
- `socks5h` vs `socks5`: resolve hostnames on the proxy side, or dns leaks.
- snap firefox/chromium ignore some flags and can't see files outside `$HOME`; put temporary profiles under `$HOME`.

## backlog

- other distros
- udp through socks5
- proxy chaining
- saving app → proxy assignments between sessions
- country lookup for proxies without one
- proxyscrape paid api (api key). its docs couldn't be found; build it once the format is known
- force mode: try a go tool (`httpx`) as root. go's own resolver may ignore `options use-vc`; if so it fails to resolve (no leak) and needs a fix
- force mode: try snap firefox inside the namespace (untested), check it runs as the user
- force mode: confirm `ip route` on the host is unchanged while running
- firefox https inspection needs `certutil` (libnss3-tools); maybe offer a hint in the health box
- readme: verify the binary name inside `tun2socks-linux-amd64.zip`
- maybe: a hint when the launched command is `ping` (proxies can't carry icmp)
- maybe: the burner/danger warning inside the tui too
- custom proxy endpoints (milestone 7): any url with one proxy per line, protocol picker for lines without one
- nuitka single binary (milestone 9): bundle assets/preload.c and the mitmproxy dependency
