"""Command line interface for AsOfTrace."""

import argparse
from contextlib import suppress
from importlib.resources import files
import json
from pathlib import Path
import sys

from .audit import audit
from .model import loads


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python3 -m asof")
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser("audit", help="write exact visibility counts to stdout")
    check.add_argument("trace", type=Path, help="UTF-8 JSON trace")
    demo = commands.add_parser("demo", help="write a self-contained interactive timeline")
    demo.add_argument("trace", type=Path, nargs="?", help="trace (default: bundled main example)")
    demo.add_argument("--out", type=Path, required=True, help="destination HTML file")
    args = parser.parse_args(argv)

    field = "trace"
    try:
        source = args.trace or files("asof").joinpath("main.json")
        data = loads(source.read_text(encoding="utf-8"))
        if args.command == "audit":
            result = json.dumps(audit(data), sort_keys=True)
            field = "stdout"
            sys.stdout.buffer.write((result + "\n").encode("utf-8"))
            sys.stdout.buffer.flush()
        else:
            from .report import render

            page = render(data)
            field = "--out"
            args.out.parent.mkdir(parents=True, exist_ok=True)
            if isinstance(source, Path) and args.out.exists() and source.samefile(args.out):
                raise ValueError("--out: input and output must be different files")
            args.out.write_text(page, encoding="utf-8", newline="\n")
    except OSError as exc:
        if field == "stdout":
            # Do not let a failed flush at interpreter shutdown replace exit 2.
            with suppress(OSError):
                sys.stdout.close()
        print(f"asof: {field}: {exc.strerror}", file=sys.stderr)
        return 2
    except (ValueError, RecursionError) as exc:
        print(f"asof: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
