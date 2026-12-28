"""One JSON document on stdout. PASS 0, BLOCK 1, invalid or unverifiable 2, REVIEW 3."""
import argparse
import hashlib
import sys
from pathlib import Path

from . import __version__, asof, budget, evidence as ev, preflight, receipt, sanitize


def parser():
    cli = argparse.ArgumentParser(
        prog="agent-governor" if Path(sys.argv[0]).name == "agent-governor" else "python3 -m agent_governor",
        description=f"agent-governor {__version__} | Offline coding-agent governance",
        epilog=__doc__,
        allow_abbrev=False,
    )
    cli.add_argument("--version", action="version", version=__version__)
    commands = cli.add_subparsers(dest="command", required=True, title="gates and workflows")

    def command(group, name, help_text, *, run=True, keyed=False):
        p = group.add_parser(name, help=help_text, description=help_text, allow_abbrev=False)
        if run:
            p.add_argument("--run-id", default="local", help="shared observer ID (default local)")
        if keyed:
            p.add_argument("--key-file", type=Path, help="private observer key, 32+ raw bytes")
        return p

    def path(p, name, help_text):
        p.add_argument("--" + name, type=Path, required=True, help=help_text)

    for name, label, arg in [
        ("preflight", "01  Lint ordered L0–L5 dispatch obligations", "prompt"),
        ("sanitize", "02  Locate hidden instructions without executing files", "repo"),
    ]:
        command(commands, name, label).add_argument(arg, type=Path)

    p = command(commands, "receipt", "03  Observe checkout and reconcile bilingual claims", run=False)
    actions = p.add_subparsers(dest="action", required=True)
    p = command(actions, "snapshot", "Capture a frozen checkout", keyed=True)
    p.add_argument("repo", type=Path)
    path(p, "out", "new snapshot file outside checkout")
    p = command(actions, "audit", "Compare two observer snapshots with a final report", keyed=True)
    path(p, "before", "initial snapshot")
    path(p, "after", "final snapshot")
    path(p, "report", "UTF-8 final narrative")
    command(commands, "asof", "04  Check causal visibility in all clock worlds").add_argument(
        "trace", type=Path)
    command(commands, "budget", "05  Solve minimal conflicts and optimal reversions").add_argument(
        "plan", type=Path)
    p = command(commands, "bundle", "06  Seal five stage records, even on BLOCK", run=False, keyed=True)
    p.add_argument("records", nargs=5, type=Path, metavar="JSON")
    path(p, "out", "new evidence directory")
    p = command(commands, "run", "Replay all six gates against a frozen final checkout", keyed=True)
    for name, label in [
        ("prompt", "L0–L5 Markdown brief"), ("repo", "checkout directory"),
        ("before", "observer snapshot from receipt snapshot"),
        ("report", "UTF-8 final narrative"), ("trace", "clock JSON"),
        ("plan", "budget JSON"), ("out", "new evidence directory outside checkout"),
    ]:
        path(p, name, label)
    p = command(commands, "verify", "Rebuild and check a sealed bundle", run=False, keyed=True)
    p.add_argument("directory", type=Path)
    return cli


def _text(path):
    data = ev.read(path)
    return data.decode("utf-8"), hashlib.sha256(data).hexdigest()


def _outside(repo, output):
    if output.resolve().is_relative_to(repo.resolve()):
        raise ValueError("observer output must be outside the observed checkout")


def _observe(args, name, key, final=None):
    def record(result, **inputs):
        return ev.stage(name, result, args.run_id, inputs)

    if name == "preflight":
        prompt, checksum = _text(args.prompt)
        return record(preflight.analyze(prompt), prompt=checksum)
    if name == "sanitize":
        if final is None:
            if args.repo.is_dir():
                final = receipt.snapshot(args.repo)
            else:
                raw = ev.read(args.repo, 2 * ev.MIB)
                return record(sanitize.analyze(args.repo), file=hashlib.sha256(raw).hexdigest())
        return record(sanitize.analyze(args.repo), tree=ev.digest(final))
    if name == "receipt":
        before = ev.unpack(ev.load(args.before, ev.MAX_RECORD), args.run_id, key)
        if final is None:
            final = ev.unpack(ev.load(args.after, ev.MAX_RECORD), args.run_id, key)
        report, checksum = _text(args.report)
        return record(receipt.analyze(before, final, report), before=ev.digest(before),
                      after=ev.digest(final), report=checksum)
    if name == "asof":
        data = ev.load(args.trace)
        return record(asof.analyze(data), trace=ev.digest(data))
    data = ev.load(args.plan)
    return record(budget.analyze(data), plan=ev.digest(data))


def dispatch(args):
    name = args.command
    key = ev.read(args.key_file, 4096) if getattr(args, "key_file", None) else None
    if name == "verify":
        return ev.verify(args.directory, key)
    if name == "receipt" and args.action == "snapshot":
        _outside(args.repo, args.out)
        obj = ev.baseline(receipt.snapshot(args.repo), args.run_id, key)
        blob = ev.encode(obj)
        if len(blob) > ev.MAX_RECORD:
            raise ValueError("snapshot exceeds 32 MiB")
        with args.out.open("xb") as stream:
            stream.write(blob)
        return {"snapshot_sha256": obj["sha256"], "run_id": args.run_id}
    if name in ev.STAGES:
        return _observe(args, name, key)
    if name == "run":
        _outside(args.repo, args.out)
        final = receipt.snapshot(args.repo)
        rows = [_observe(args, gate, key, final) for gate in ev.STAGES]
        if receipt.snapshot(args.repo) != final:
            raise ValueError("checkout changed during observation")
    else:
        rows = [ev.load(p, ev.MAX_RECORD) for p in args.records]
    report = ev.assemble(rows, key)
    ev.publish(report, args.out)
    return report


def main():
    args = parser().parse_args()
    try:
        result = dispatch(args)
        sys.stdout.buffer.write(ev.encode(result))
        return {"PASS": 0, "BLOCK": 1, "REVIEW": 3}[result.get("verdict", "PASS")]
    except (OSError, ValueError, RecursionError) as error:
        print(f"agent-governor: {error}", file=sys.stderr)
        return 2


def cli():
    """Shared flush/error handling for module and installed entry points."""
    try:
        return main()
    finally:
        try:
            sys.stdout.flush()
        except OSError as error:
            # Avoid a second failed flush replacing exit 2 with 120 at shutdown.
            sys.stdout = None
            print(f"agent-governor: {error}", file=sys.stderr)
            sys.exit(2)


if __name__ == "__main__":
    sys.exit(cli())
