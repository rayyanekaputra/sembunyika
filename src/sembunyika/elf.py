"""is a program dynamically linked? (can LD_PRELOAD reach it?)

linux programs are elf files. a dynamically linked one names an
"interpreter" (PT_INTERP, e.g. /lib64/ld-linux-x86-64.so.2): the dynamic
linker that loads its libraries, and that also honours LD_PRELOAD. a static
program has no interpreter, so there is nothing to hook.

format: the elf spec / `man 5 elf`.
"""

from __future__ import annotations

import os
import shutil
import struct
from dataclasses import dataclass

PT_INTERP = 3
# go programs carry this in their .go.buildinfo section. go makes its own
# system calls instead of calling libc's connect(), so LD_PRELOAD can't catch
# them even when they are dynamically linked (checked for real: a go tool's
# traffic went straight past the hook).
GO_MAGIC = b"\xff Go buildinf:"


@dataclass
class Program:
    path: str  # the file that actually runs (a script's interpreter, if a script)
    kind: str  # dynamic, static, go, not-a-program, missing
    setuid: bool = False
    script: str | None = None  # the script, if `path` is its interpreter

    @property
    def preloadable(self) -> bool:
        return self.kind == "dynamic" and not self.setuid


def elf_kind(path: str) -> str:
    try:
        with open(path, "rb") as f:
            head = f.read(64)
            if len(head) < 52 or head[:4] != b"\x7fELF":
                return "not-a-program"
            bits64 = head[4] == 2
            end = "<" if head[5] == 1 else ">"
            if bits64:
                phoff, = struct.unpack_from(end + "Q", head, 32)
                phentsize, phnum = struct.unpack_from(end + "HH", head, 54)
            else:
                phoff, = struct.unpack_from(end + "I", head, 28)
                phentsize, phnum = struct.unpack_from(end + "HH", head, 42)
            for i in range(phnum):
                f.seek(phoff + i * phentsize)
                ptype, = struct.unpack(end + "I", f.read(4))
                if ptype == PT_INTERP:
                    return "dynamic"
            return "static"
    except OSError:
        return "missing"
    except struct.error:
        return "not-a-program"


def is_go(path: str) -> bool:
    import mmap

    try:
        with open(path, "rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as m:
            return m.find(GO_MAGIC) != -1
    except (OSError, ValueError):
        return False


def shebang(path: str) -> list[str] | None:
    try:
        with open(path, "rb") as f:
            first = f.readline(256)
    except OSError:
        return None
    if not first.startswith(b"#!"):
        return None
    parts = first[2:].decode(errors="replace").split()
    return parts or None


def inspect(command: str, which=shutil.which) -> Program:
    """follow a command (name or path, maybe a #! script) to what really runs."""
    path = command if "/" in command else which(command)
    if not path or not os.path.exists(path):
        return Program(command, "missing")
    path = os.path.realpath(path)
    interp = shebang(path)
    script = None
    if interp:
        script = path
        exe = interp[0]
        if os.path.basename(exe) == "env" and len(interp) > 1:
            args = [a for a in interp[1:] if not a.startswith("-")]
            exe = (which(args[0]) or args[0]) if args else exe
        path = os.path.realpath(exe) if os.path.exists(exe) else exe
        if not os.path.exists(path):
            return Program(path, "missing", script=script)
    setuid = bool(os.stat(path).st_mode & 0o6000)
    kind = elf_kind(path)
    if kind in ("dynamic", "static") and is_go(path):
        kind = "go"
    return Program(path, kind, setuid, script)
