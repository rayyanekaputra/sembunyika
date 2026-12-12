"""entry point: `sembunyika` or `python -m sembunyika`."""

from __future__ import annotations

import sys


def main() -> None:
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        print("sembunyika is interactive: run it in a terminal.", file=sys.stderr)
        sys.exit(2)
    from .app import Sembunyika

    Sembunyika().run()


if __name__ == "__main__":
    main()
