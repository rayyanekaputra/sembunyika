import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from sembunyika import elf, launch
from sembunyika.elf import Program


class Elf(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_dynamic(self):
        self.assertEqual(elf.inspect(sys.executable).kind, "dynamic")
        self.assertTrue(elf.inspect(sys.executable).preloadable)

    def test_static(self):
        cc = shutil.which("cc")
        if not cc:
            self.skipTest("no c compiler")
        src = self.dir / "s.c"
        src.write_text("int main(void){return 0;}\n")
        out = self.dir / "s"
        if subprocess.run([cc, "-static", "-o", str(out), str(src)], capture_output=True).returncode:
            self.skipTest("no static libc")
        self.assertEqual(elf.inspect(str(out)).kind, "static")

    def test_go(self):
        fake = self.dir / "gotool"
        fake.write_bytes(Path(sys.executable).read_bytes()[:4096] + b"\x00" * 64 + elf.GO_MAGIC + b"\x00" * 64)
        fake.chmod(0o755)
        self.assertEqual(elf.inspect(str(fake)).kind, "go")
        self.assertFalse(elf.inspect(str(fake)).preloadable)

    def test_scripts(self):
        script = self.dir / "iloveyou.py"
        script.write_text("#!/usr/bin/env python3\nprint('hi')\n")
        script.chmod(0o755)
        p = elf.inspect(str(script), which=lambda c: sys.executable if c == "python3" else shutil.which(c))
        self.assertEqual((p.kind, p.script), ("dynamic", str(script.resolve())))
        direct = self.dir / "direct"
        direct.write_text(f"#!{sys.executable}\n")
        self.assertEqual(elf.inspect(str(direct)).path, os.path.realpath(sys.executable))

    def test_text_and_missing(self):
        txt = self.dir / "notes.txt"
        txt.write_text("hello")
        self.assertEqual(elf.inspect(str(txt)).kind, "not-a-program")
        self.assertEqual(elf.inspect("definitely-not-a-command-xyz").kind, "missing")


def fake_inspect(kind, setuid=False, script=None):
    return lambda c: Program(f"/usr/bin/{c}", kind, setuid, script)


class AutoMode(unittest.TestCase):
    def test_rules_without_root(self):
        pm = launch.pick_mode
        self.assertEqual(pm("firefox", root=False, inspect=fake_inspect("dynamic")).mode, "browser")
        self.assertEqual(pm("curl", root=False, inspect=fake_inspect("dynamic")).mode, "preload")
        go = pm("httpx", root=False, inspect=fake_inspect("go"))
        self.assertIsNone(go.mode)
        self.assertIn("go program", go.reason)
        self.assertIn("sudo sembunyika", go.reason)
        self.assertIsNone(pm("tool", root=False, inspect=fake_inspect("static")).mode)
        self.assertIn("setuid", pm("ping", root=False, inspect=fake_inspect("dynamic", setuid=True)).reason)
        self.assertEqual(pm("nope", root=False, inspect=fake_inspect("missing")).reason, "nope not found")

    def test_rules_with_root(self):
        for cmd, kind in (("firefox", "dynamic"), ("curl", "dynamic"), ("httpx", "go")):
            self.assertEqual(launch.pick_mode(cmd, root=True, inspect=fake_inspect(kind)).mode, "force")

    def test_manual_override(self):
        pm = launch.pick_mode
        self.assertEqual(pm("firefox", "preload", root=True, inspect=fake_inspect("dynamic")).mode, "preload")
        self.assertEqual(pm("firefox", "browser", root=True, inspect=fake_inspect("dynamic")).mode, "browser")
        self.assertIsNone(pm("curl", "browser", root=False, inspect=fake_inspect("dynamic")).mode)
        self.assertIsNone(pm("curl", "force", root=False, inspect=fake_inspect("dynamic")).mode)
        self.assertIsNone(pm("httpx", "preload", root=True, inspect=fake_inspect("go")).mode)

    def test_script_reason(self):
        c = launch.pick_mode("./iloveyou.py", root=False, inspect=fake_inspect("dynamic", script="/x/iloveyou.py"))
        self.assertIn("iloveyou.py runs on", c.reason)


if __name__ == "__main__":
    unittest.main()
