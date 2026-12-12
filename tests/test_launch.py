import tempfile
import unittest
from pathlib import Path

from sembunyika import launch
from sembunyika.launch import Browser


class Find(unittest.TestCase):
    def test_snap_preferred(self):
        b = launch.find_browser("firefox", which=lambda e: "/usr/bin/firefox", exists=lambda p: p == "/snap/bin/firefox")
        self.assertEqual((b.exe, b.snap, b.kind), (["/snap/bin/firefox"], True, "firefox"))

    def test_path(self):
        b = launch.find_browser("chrome", which=lambda e: "/opt/google/chrome/google-chrome" if e == "google-chrome" else None,
                                exists=lambda p: False)
        self.assertEqual((b.kind, b.snap), ("chromium", False))

    def test_flatpak(self):
        b = launch.find_browser(
            "brave", which=lambda e: "/usr/bin/flatpak" if e == "flatpak" else None,
            exists=lambda p: p.endswith("com.brave.Browser") and p.startswith("/var"),
        )
        self.assertEqual(b.exe, ["flatpak", "run", "com.brave.Browser"])

    def test_missing_and_unknown(self):
        self.assertIsNone(launch.find_browser("firefox", which=lambda e: None, exists=lambda p: False))
        self.assertIsNone(launch.find_browser("curl"))


class Profiles(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp()

    def tearDown(self):
        import shutil
        shutil.rmtree(self.home, ignore_errors=True)

    def test_parent_dirs(self):
        snap = Browser("firefox", ["/snap/bin/firefox"], "firefox", snap=True)
        flat = Browser("brave", ["flatpak"], "chromium", flatpak="com.brave.Browser")
        plain = Browser("chrome", ["/usr/bin/google-chrome"], "chromium")
        self.assertEqual(launch.profile_parent(snap, self.home), Path(self.home, "snap/firefox/common/sembunyika"))
        self.assertEqual(launch.profile_parent(flat, self.home), Path(self.home, ".var/app/com.brave.Browser/sembunyika"))
        self.assertEqual(launch.profile_parent(plain, self.home), Path(self.home, ".cache/sembunyika/profiles"))

    def test_firefox_profile(self):
        b = Browser("firefox", ["/snap/bin/firefox"], "firefox", snap=True)
        l = launch.prepare(b, 41234, "https://x.test/", home=self.home)
        self.assertTrue(str(l.profile).startswith(self.home))
        js = (l.profile / "user.js").read_text()
        self.assertIn('user_pref("network.proxy.socks_port", 41234);', js)
        self.assertIn('user_pref("network.proxy.socks_remote_dns", true);', js)
        self.assertIn('user_pref("network.proxy.socks", "127.0.0.1");', js)
        self.assertIn('user_pref("network.trr.mode", 5);', js)
        self.assertEqual(l.argv[:2], ["/snap/bin/firefox", "--no-remote"])
        self.assertIn(str(l.profile), l.argv)
        l.cleanup()
        self.assertFalse(l.profile.exists())

    def test_chromium_args(self):
        b = Browser("chrome", ["/usr/bin/google-chrome"], "chromium")
        l = launch.prepare(b, 41234, home=self.home)
        self.assertIn("--proxy-server=socks5://127.0.0.1:41234", l.argv)
        self.assertIn(f"--user-data-dir={l.profile}", l.argv)
        self.assertTrue(any(a.startswith("--host-resolver-rules=MAP * ~NOTFOUND") for a in l.argv))
        l.cleanup()


if __name__ == "__main__":
    unittest.main()
