import argparse
import io
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from sembunyika import cli
from sembunyika.feed import ALIVE, DEAD, Proxy


class Parsing(unittest.TestCase):
    def test_subcommands(self):
        a = cli.build_parser().parse_args(["fetch", "--protocol", "socks5", "--country", "SG", "-o", "x.txt"])
        self.assertEqual((a.cmd, a.protocol, a.country, a.output), ("fetch", "socks5", "SG", "x.txt"))
        self.assertEqual(cli.make_filter(a).text, "sg")
        a = cli.build_parser().parse_args(["run", "--failover", "--", "firefox", "https://x.test"])
        self.assertEqual((a.mode, a.failover, a.command), ("auto", True, ["--", "firefox", "https://x.test"]))
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            cli.build_parser().parse_args(["fetch", "--protocol", "ftp"])

    def test_browser_for(self):
        self.assertEqual(cli.browser_for("/usr/bin/google-chrome"), "chrome")
        self.assertEqual(cli.browser_for("firefox"), "firefox")
        self.assertEqual(cli.browser_for("brave-browser"), "brave")
        self.assertIsNone(cli.browser_for("curl"))

    def test_pick_mode(self):
        self.assertEqual(cli.pick_mode("firefox", "auto")[0], "browser")
        self.assertIsNone(cli.pick_mode("python3", "auto")[0])
        self.assertIn("aren't built yet", cli.pick_mode("python3", "auto")[1])
        self.assertIsNone(cli.pick_mode("curl", "browser")[0])
        self.assertIsNone(cli.pick_mode("firefox", "force")[0])

    def test_read_proxies(self):
        with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as f:
            f.write("socks5://1.2.3.4:1080\n# c\nhttp://5.6.7.8:80\n")
        try:
            with redirect_stderr(io.StringIO()) as e:
                got = cli.read_proxies([f.name, "9.9.9.9:3128", "socks5://1.2.3.4:1080", "garbage"])
            self.assertEqual([p.url for p in got],
                             ["socks5://1.2.3.4:1080", "http://5.6.7.8:80", "http://9.9.9.9:3128"])
            self.assertIn("skipped 'garbage'", e.getvalue())
        finally:
            Path(f.name).unlink()


def fake_test_all(results):
    async def run(proxies, real=None, on_result=None, **kw):
        for p in proxies:
            p.state, p.latency_ms = results.get(p.host, (DEAD, None))
            p.error = "" if p.state == ALIVE else "timed out"
            if on_result:
                on_result(p)
    return run


class Commands(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.proxies = [Proxy("socks5", "1.1.1.1", 1080, "sg"), Proxy("http", "2.2.2.2", 80, "id"),
                        Proxy("socks4", "3.3.3.3", 4145)]
        p = mock.patch.multiple(
            "sembunyika.cli.tester",
            real_ip=mock.AsyncMock(return_value="192.0.2.1"),
            test_all=fake_test_all({"1.1.1.1": (ALIVE, 300), "2.2.2.2": (ALIVE, 100)}),
        )
        p.start()
        self.addCleanup(p.stop)
        f = mock.patch("sembunyika.cli.feed.fetch", mock.AsyncMock(return_value=self.proxies))
        f.start()
        self.addCleanup(f.stop)

    async def run_cmd(self, argv):
        a = cli.build_parser().parse_args(argv)
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = await {"fetch": cli.cmd_fetch, "test": cli.cmd_test, "run": cli.cmd_run}[a.cmd](a)
        return code, out.getvalue(), err.getvalue()

    async def test_fetch_ranks_and_writes(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d, "w.txt")
            code, out, err = await self.run_cmd(["fetch", "-o", str(path)])
            self.assertEqual(code, 0)
            self.assertEqual([l.split()[0] for l in out.splitlines()], ["http://2.2.2.2:80", "socks5://1.1.1.1:1080"])
            self.assertEqual(path.read_text(), "http://2.2.2.2:80\nsocks5://1.1.1.1:1080\n")
            self.assertIn("2 working", err)

    async def test_fetch_filter_and_all(self):
        code, out, _ = await self.run_cmd(["fetch", "--protocol", "socks4", "--all"])
        self.assertEqual(code, 1)  # nothing working
        self.assertIn("dead: timed out", out)
        self.assertNotIn("1.1.1.1", out)

    async def test_run_refuses_non_browser(self):
        code, _, err = await self.run_cmd(["run", "--", "curl", "https://x"])
        self.assertEqual(code, 2)
        self.assertIn("not a browser", err)

    async def test_run_needs_command(self):
        code, _, err = await self.run_cmd(["run"])
        self.assertEqual(code, 2)
        self.assertIn("nothing to run", err)


if __name__ == "__main__":
    unittest.main()
