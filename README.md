# sembunyika

makassar-bahasa dialect for "hide me". pick an app, pick a proxy, and everything that app sends goes through it.

no system-wide vpn stuff, no touching your network settings. only the apps you launch from here get proxied. each app can have its own proxy, and you see every connection live, burp-style.

> **⚠ danger:** these are public proxies. do not login to anything with this proxy. use it as one-time-use stuff. **a burner**. whoever runs the proxy can see (and mess with) anything that isn't encrypted.

## what it does

- grabs free proxies from proxyscrape.com, tests them in the background, ranks them by speed
- flags the sneaky ones that leak your real ip (`! leaks ip`)
- launches browsers, cli tools, whatever, through the proxy you picked
- live log of every connection each app makes
- kill switch by default: if the proxy dies, the app gets blocked, never a direct connection
- optional https inspection (decrypts traffic with its own ca, per app, never installed system-wide)
- `y` to copy a proxy if you'd rather set it up in some app yourself

## install

needs ubuntu (26.04 tested), python 3.12+ and [uv](https://docs.astral.sh/uv/).

```
sudo apt install wl-clipboard     # so y copy works (gnome terminal ignores osc 52)
uv sync
uv run sembunyika
```

optional:

- `tun2socks` (xjasonlyu, v2.7.0) in `/usr/local/bin` for force mode
- `gcc` for preload mode (builds its little library on first use)
- `libnss3-tools` if you want https inspection in firefox

## the tui

just run `uv run sembunyika`. two tabs, `tab` to switch.

**proxies**

| key | does |
|---|---|
| `↑↓` | move |
| `enter` | use this proxy (opens the launch dialog) |
| `y` | copy it (url, ip:port, or proxychains line) |
| `t` | test it right now |
| `/` | filter |
| `p` | filter by protocol |
| `r` | refresh the list |

**apps**

| key | does |
|---|---|
| `a` | launch an app |
| `enter` | live log for that app |
| `l` | live log for all apps |
| `x` | stop the app |

in the launch dialog, `ctrl+f` toggles failover and `ctrl+t` toggles https inspection. in the live log, `space` pauses, `/` filters and `f` fails over to the next proxy when yours died.

## cli

same stuff, no tui:

```
uv run sembunyika fetch --protocol socks5 -o w.txt  # fetch + test, print working proxies
uv run sembunyika test socks5://1.2.3.4:1080 w.txt  # test given proxies
uv run sembunyika run -- firefox                    # firefox through the fastest working proxy
uv run sembunyika run --failover --country sg -- google-chrome
uv run sembunyika run -- python3 iloveyou.py        # any dynamically linked tool (preload)
uv run sembunyika run --inspect -- curl https://x   # decrypt and print each request
sudo uv run sembunyika run -- httpx -u https://x    # force mode: own network, needs tun2socks
```

`--proxy socks5://ip:port` picks a specific one, otherwise it takes the fastest. `--mode` forces a mode, otherwise it picks one for you.

## modes (aka how it forces apps through)

every app talks to one local socks5 relay inside sembunyika, and the relay sends it on to that app's proxy. there are 3 ways to get an app into the relay:

| mode | root? | how | good for |
|---|---|---|---|
| **browser** | no | temp profile with the proxy set, dns included | browsers. fully safe |
| **preload** | no | `LD_PRELOAD` hooks `connect()` | curl, python, ssh, most normal tools |
| **force** | **yes** | app gets its own network namespace, only way out is the proxy | anything. go tools, static binaries, paranoid stuff |

by default it picks the mode for you (browsers → browser, normal tools → preload, static/go binaries → tells you to use force).

**sudo vs no sudo, in short:** without sudo the app is *asked* to use the proxy. with sudo + force mode it *can't* do anything else. no route out, no dns leak, and if the proxy dies the app just has no internet. the app itself still runs as you, not root. sudo is only for building its little private network.

## testing if it actually works

don't use `ping`. ping is icmp, and proxies only carry tcp. it'll always fail, that's normal lol.

do this instead:

```
uv run sembunyika run -- curl -s https://api.ipify.org
```

you should see the proxy's ip, not yours (your real ip is in the health bar). for browsers, open `ipleak.net` and check the ip and dns.

in the tui: `t` on a proxy tests it, and the live log filling up while you browse means traffic is going through.

## heads up

- free proxies are free for a reason: lots of them are dead, slow, or leak your ip. sembunyika tests and flags them but yeah
- apps that pin certificates will refuse to connect when https inspection is on. that's expected
- preload mode misses static binaries, udp and custom dns. use force mode for those

## tests

```
uv run python -m unittest discover -s tests -t .
```

no internet needed, everything runs against fake servers on 127.0.0.1.

## credits

created by rayyanekaputra and opus 5.5. proxies from [proxyscrape.com](https://proxyscrape.com).

dev notes are in `AGENTS.md` and `PLAN.md`.
