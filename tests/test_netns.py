"""force mode without root: commands go to a fake runner."""

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from sembunyika import netns
from sembunyika.netns import ForceError, ForceNet


class Recorder:
    def __init__(self, fail_on=None):
        self.cmds, self.fail_on = [], fail_on

    def __call__(self, cmd):
        self.cmds.append(cmd)
        if self.fail_on and self.fail_on in " ".join(cmd):
            raise ForceError("boom")


class Net(unittest.TestCase):
    def setUp(self):
        self.etc = Path(tempfile.mkdtemp())

    def test_subnets(self):
        self.assertEqual(netns.subnet(0), ("10.214.0.1", "10.214.0.2"))
        self.assertEqual(netns.subnet(1), ("10.214.0.5", "10.214.0.6"))
        self.assertEqual(netns.subnet(64), ("10.214.1.1", "10.214.1.2"))
        with self.assertRaises(ValueError):
            netns.subnet(16384)

    def test_setup_commands(self):
        rec = Recorder()
        net = ForceNet(3, runner=rec, etc=self.etc)
        net.setup()
        flat = [" ".join(c) for c in rec.cmds]
        self.assertEqual(flat[0], "ip netns add smbk3")
        self.assertIn("ip link add vh-smbk3 type veth peer name vn-smbk3", flat)
        self.assertIn("ip -n smbk3 tuntap add mode tun dev smbk0", flat)
        self.assertIn("ip -n smbk3 addr add 198.18.0.1/15 dev smbk0", flat)
        self.assertEqual(flat[-1], "ip -n smbk3 route add default via 198.18.0.1 dev smbk0")
        resolv = (self.etc / "smbk3" / "resolv.conf").read_text()
        self.assertIn("options use-vc", resolv)

    def test_failed_setup_cleans_up(self):
        rec = Recorder(fail_on="tuntap")
        net = ForceNet(0, runner=rec, etc=self.etc)
        with self.assertRaises(ForceError):
            net.setup()
        flat = [" ".join(c) for c in rec.cmds]
        self.assertIn("ip netns del smbk0", flat)
        self.assertFalse((self.etc / "smbk0").exists())

    def test_teardown_twice_is_fine(self):
        rec = Recorder(fail_on="del")  # already gone
        net = ForceNet(0, runner=rec, etc=self.etc)
        net.teardown_sync()
        net.teardown_sync()

    def test_tun2socks_points_at_relay_on_veth(self):
        net = ForceNet(0, runner=Recorder(), etc=self.etc)
        cmd = net.tun2socks_command("/usr/local/bin/tun2socks", 40000)
        self.assertEqual(cmd[:4], ["ip", "netns", "exec", "smbk0"])
        self.assertEqual(cmd[-4:], ["--device", "smbk0", "--proxy", "socks5://10.214.0.1:40000"])

    def test_app_runs_as_real_user(self):
        net = ForceNet(0, runner=Recorder(), etc=self.etc)
        user = netns.RealUser(1000, 1000, "moke", "/home/moke", {"HOME": "/home/moke", "DISPLAY": ":0"})
        cmd = net.app_command(["firefox", "--x"], user)
        self.assertEqual(cmd[:4], ["ip", "netns", "exec", "smbk0"])
        self.assertIn("--reuid=1000", cmd)
        self.assertIn("--regid=1000", cmd)
        i = cmd.index("env")
        self.assertEqual(cmd[i + 1], "-i")  # nothing from root's env leaks in
        self.assertIn("DISPLAY=:0", cmd)
        self.assertEqual(cmd[-2:], ["firefox", "--x"])


class User(unittest.TestCase):
    def test_from_sudo(self):
        pw = SimpleNamespace(pw_dir="/home/moke", pw_name="moke")
        env = {"SUDO_UID": "1000", "SUDO_GID": "1001", "DISPLAY": ":0", "HOME": "/root", "SECRET": "x"}
        u = netns.real_user(env, getpwuid=lambda uid: pw)
        self.assertEqual((u.uid, u.gid, u.home), (1000, 1001, "/home/moke"))
        self.assertEqual(u.env["HOME"], "/home/moke")
        self.assertEqual(u.env["XDG_RUNTIME_DIR"], "/run/user/1000")
        self.assertNotIn("SECRET", u.env)

    def test_find_tun2socks(self):
        self.assertIsNone(netns.find_tun2socks(which=lambda c: None))
        self.assertEqual(netns.find_tun2socks(which=lambda c: "/x/" + c), "/x/tun2socks")


if __name__ == "__main__":
    unittest.main()
