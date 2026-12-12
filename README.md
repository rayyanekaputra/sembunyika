# sembunyika

makassar-bahasa dialect for "hide me". pick an app, pick a proxy, and everything that app sends goes through it.

```
uv run sembunyika                                   # the tui
uv run sembunyika fetch --protocol socks5 -o w.txt  # fetch + test, print working proxies
uv run sembunyika test socks5://1.2.3.4:1080 w.txt  # test given proxies
uv run sembunyika run -- firefox                    # firefox through the fastest working proxy
uv run sembunyika run --failover --country sg -- google-chrome
uv run sembunyika run -- python3 iloveyou.py        # any dynamically linked tool (preload)
uv run sembunyika run --inspect -- curl https://x   # decrypt and print each request
sudo uv run sembunyika run -- httpx -u https://x    # force mode: own network, needs tun2socks
uv run python -m unittest discover -s tests -t .    # tests
```

system packages: `sudo apt install wl-clipboard` (copy with `y`; gnome terminal ignores osc 52).

see `AGENTS.md` and `PLAN.md`.
