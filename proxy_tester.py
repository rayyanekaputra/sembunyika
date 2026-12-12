#!/usr/bin/env python3
"""Simple proxy tester (stdlib only). Supports http, socks4, socks5.

Usage:
  python proxy_tester.py socks5://user:pass@1.2.3.4:1080 http://5.6.7.8:3128
  python proxy_tester.py -f proxies.txt -t 8 -w 50
  python proxy_tester.py --fetch --protocol socks5 -o working.txt
"""
import argparse, base64, ipaddress, socket, struct, time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit
from urllib.request import urlopen

TARGET_HOST, TARGET_PORT = "api.ipify.org", 80
API_URL = ("https://api.proxyscrape.com/v4/free-proxy-list/get"
           "?request=display_proxies&proxy_format=protocolipport&format=text")


def fetch_proxies(protocol=None):
    url = API_URL + (f"&protocol={protocol}" if protocol else "")
    with urlopen(url, timeout=30) as r:
        return [l.strip() for l in r.read().decode().splitlines() if "://" in l]


def recv_exact(s, n):
    buf = b""
    while len(buf) < n:
        chunk = s.recv(n - len(buf))
        if not chunk:
            raise ConnectionError("proxy closed connection")
        buf += chunk
    return buf


def socks5_handshake(s, user, pwd):
    methods = b"\x00\x02" if user else b"\x00"
    s.sendall(b"\x05" + bytes([len(methods)]) + methods)
    ver, method = recv_exact(s, 2)
    if method == 0x02:
        u, p = user.encode(), (pwd or "").encode()
        s.sendall(b"\x01" + bytes([len(u)]) + u + bytes([len(p)]) + p)
        if recv_exact(s, 2)[1] != 0:
            raise ConnectionError("socks5 auth failed")
    elif method != 0x00:
        raise ConnectionError("socks5: no acceptable auth method")
    host = TARGET_HOST.encode()
    s.sendall(b"\x05\x01\x00\x03" + bytes([len(host)]) + host + struct.pack(">H", TARGET_PORT))
    _, rep, _, atyp = recv_exact(s, 4)
    if rep != 0:
        raise ConnectionError(f"socks5 connect failed (code {rep})")
    recv_exact(s, {1: 4, 4: 16}.get(atyp) or recv_exact(s, 1)[0])
    recv_exact(s, 2)


def socks4_handshake(s, user):
    # SOCKS4a: lets the proxy resolve the hostname
    s.sendall(b"\x04\x01" + struct.pack(">H", TARGET_PORT) + b"\x00\x00\x00\x01"
              + (user or "").encode() + b"\x00" + TARGET_HOST.encode() + b"\x00")
    if recv_exact(s, 8)[1] != 0x5A:
        raise ConnectionError("socks4 request rejected")


def http_get(s, absolute=False, auth=None):
    path = f"http://{TARGET_HOST}/" if absolute else "/"
    req = f"GET {path} HTTP/1.1\r\nHost: {TARGET_HOST}\r\nConnection: close\r\n"
    if auth:
        req += f"Proxy-Authorization: Basic {auth}\r\n"
    s.sendall((req + "\r\n").encode())
    data = b""
    while chunk := s.recv(4096):
        data += chunk
    head, _, body = data.partition(b"\r\n\r\n")
    status = head.split(b"\r\n", 1)[0].decode(errors="replace")
    if " 200 " not in status + " ":
        raise ConnectionError(f"bad response: {status}")
    return body.decode(errors="replace").strip()


def test_proxy(url, timeout):
    if "://" not in url:
        url = "http://" + url
    u = urlsplit(url)
    scheme = u.scheme.lower()
    start = time.perf_counter()
    try:
        with socket.create_connection((u.hostname, u.port), timeout=timeout) as s:
            s.settimeout(timeout)
            if scheme in ("socks5", "socks5h"):
                socks5_handshake(s, u.username, u.password)
                ip = http_get(s)
            elif scheme in ("socks4", "socks4a"):
                socks4_handshake(s, u.username)
                ip = http_get(s)
            elif scheme in ("http", "https"):
                auth = None
                if u.username:
                    auth = base64.b64encode(f"{u.username}:{u.password or ''}".encode()).decode()
                ip = http_get(s, absolute=True, auth=auth)
            else:
                raise ValueError(f"unsupported scheme {scheme}")
        ipaddress.ip_address(ip)  # sanity check the body is an IP
        ms = (time.perf_counter() - start) * 1000
        return True, f"OK   {url}  exit_ip={ip}  {ms:.0f}ms"
    except Exception as e:
        return False, f"FAIL {url}  {type(e).__name__}: {e}"


def main():
    ap = argparse.ArgumentParser(description="Test http/socks4/socks5 proxies")
    ap.add_argument("proxies", nargs="*", help="scheme://[user:pass@]host:port")
    ap.add_argument("-f", "--file", help="file with one proxy per line")
    ap.add_argument("-t", "--timeout", type=float, default=10)
    ap.add_argument("-w", "--workers", type=int, default=20)
    ap.add_argument("--fetch", action="store_true", help="download a fresh list from ProxyScrape")
    ap.add_argument("--protocol", choices=["http", "socks4", "socks5"], help="with --fetch: only this type")
    ap.add_argument("-o", "--output", help="write working proxies here")
    a = ap.parse_args()

    proxies = list(a.proxies)
    if a.file:
        with open(a.file) as fh:
            proxies += [l.strip() for l in fh if l.strip() and not l.startswith("#")]
    if a.fetch:
        fetched = fetch_proxies(a.protocol)
        print(f"fetched {len(fetched)} proxies from ProxyScrape\n", flush=True)
        proxies += fetched
    proxies = list(dict.fromkeys(proxies))  # drop duplicates
    if not proxies:
        ap.error("no proxies given")

    working = []
    with ThreadPoolExecutor(a.workers) as ex:
        for p, (good, msg) in zip(proxies, ex.map(lambda p: test_proxy(p, a.timeout), proxies)):
            if good:
                working.append(p)
            print(msg, flush=True)
    print(f"\n{len(working)}/{len(proxies)} working")
    if a.output:
        with open(a.output, "w") as fh:
            fh.write("\n".join(working) + "\n")
        print(f"saved to {a.output}")


if __name__ == "__main__":
    main()
