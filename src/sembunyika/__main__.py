"""entry point: `sembunyika` or `python -m sembunyika`."""

from __future__ import annotations

import sys


def main() -> None:
    args = sys.argv[1:]
    if args:
        from .cli import run_cli

        sys.exit(run_cli(args))
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        print("sembunyika is interactive: run it in a terminal (or see sembunyika --help).", file=sys.stderr)
        sys.exit(2)
    from .app import Sembunyika

    Sembunyika().run()


if __name__ == "__main__":
    main()
