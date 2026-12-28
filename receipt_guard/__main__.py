"""Command-line interface for a trusted observer process."""
import argparse
import json
import os
from pathlib import Path
import secrets
import stat
import sys

from . import __version__, ledger, sanitize
from .verify import verify


def parser():
    cli = argparse.ArgumentParser(prog="receipt-guard", description=(
        "Offline Git worktree disclosure audit. Run from a trusted observer directory. "
        "Keep the key and evidence outside the checkout."))
    cli.add_argument("--version", action="version", version=__version__)
    commands = cli.add_subparsers(required=True, dest="command")
    key = commands.add_parser("keygen", help="create a private observer key (exclusive)")
    key.add_argument("--key", type=Path, required=True)
    for name, help_text in [
        ("snapshot", "seal a baseline of a standalone Git checkout"),
        ("receipt", "compare with a sealed baseline and seal the final delta"),
        ("verify-report", "audit UTF-8 English or Chinese claims against sealed evidence"),
    ]:
        cmd = commands.add_parser(name, help=help_text)
        cmd.add_argument("--key", type=Path, required=True)
        cmd.add_argument("--run-id", required=True, help="unique trusted run identifier")
        if name != "verify-report":
            cmd.add_argument("root", type=Path)
            cmd.add_argument("--out", required=True, type=Path, help="new external JSON file")
        if name != "snapshot":
            cmd.add_argument("--before", type=Path, required=True, help="pinned baseline")
        if name == "snapshot":
            cmd.add_argument("--watch", type=Path, help="external JSON watch list")
        if name == "receipt":
            cmd.add_argument("--tests", choices=["passed", "failed", "unknown"], default="unknown",
                             help="attestation supplied by observer, never runs target code")
        if name == "verify-report":
            cmd.add_argument("--receipt", type=Path, required=True)
            cmd.add_argument("--report", type=Path, required=True)
    scan = commands.add_parser("sanitize-scan", help="read-only scan of a UTF-8 file or tree")
    scan.add_argument("target", type=Path)
    scan.add_argument("--preview", action="store_true", help="include reversible escaped text")
    return cli


def _save(path, data):
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as fh:
        fh.write(data)


def _key(path):
    with os.fdopen(os.open(path, ledger.READ), "rb") as fh:
        info = os.fstat(fh.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077 or info.st_nlink != 1:
            raise ValueError("expected private, unlinked-to observer key (mode 0600)")
        key = fh.read(33)
        if len(key) != 32:
            raise ValueError("expected a 32-byte observer key")
        return key


def _entries(target):
    if target.is_symlink():
        raise ValueError("target must not be a symbolic link")
    if target.is_dir():
        fd = os.open(target, ledger.READ | os.O_DIRECTORY)
        try:
            yield from ledger.walk(fd, capture=lambda _: True)
        finally:
            os.close(fd)
    else:
        yield (target.name, *ledger._read(None, target, target.lstat(), True))


def scan_target(target, preview):
    alerts = reviews = skipped = scanned = 0
    for path, entry, data in _entries(target):
        if entry is None:
            continue
        record = {"path": path}
        try:
            if data is None or b"\0" in data:
                raise ValueError
            text = data.decode("utf-8")
        except ValueError:
            record["skipped"] = "link, oversized, binary or invalid UTF-8"
            skipped += 1
        else:
            scanned += 1
            findings = sanitize.scan(text)
            if findings:
                record["findings"] = findings
                if any(f["severity"] == "alert" for f in findings):
                    alerts += 1
                else:
                    reviews += 1
            if preview:
                record["preview"] = sanitize.preview(text)
        if len(record) > 1:
            print(json.dumps(record, ensure_ascii=True))
    print(json.dumps(dict(scanned=scanned, alerts=alerts, review_only=reviews, skipped=skipped)))
    return 1 if alerts else 3 if skipped or reviews else 0


def _load(path):
    def unique(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError("duplicate JSON field")
        return result

    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique)


def main():
    args = parser().parse_args()
    if args.command == "sanitize-scan":
        return scan_target(args.target, args.preview)
    if args.command == "keygen":
        _save(args.key, secrets.token_bytes(32))
        return 0
    if hasattr(args, "root"):
        for name in ("key", "before", "out", "watch"):
            path = getattr(args, name, None)
            if path and path.resolve().is_relative_to(args.root.resolve()):
                raise ValueError("keep key, policy and evidence outside checkout")
    key = _key(args.key)
    run = args.run_id
    if args.command == "snapshot":
        payload = ledger.snapshot(args.root, run, _load(args.watch) if args.watch else [])
    else:
        before = ledger.authenticate(_load(args.before), key, "snapshot", run)
        if args.command == "verify-report":
            evidence = ledger.authenticate(_load(args.receipt), key, "receipt", run)
            ledger.check_binding(before, evidence)
            with args.report.open("rb") as stream:
                raw = stream.read(262145)
            if len(raw) > 262144:
                raise ValueError("report exceeds 256 KiB")
            result = verify(evidence, raw.decode("utf-8"))
            result["report_sha256"] = ledger.digest(raw)
            print(json.dumps(result, indent=2, ensure_ascii=True))
            return 1 if result["violations"] else 3 if result["unverified"] else 0
        specs = [{k: w[k] for k in ("path", "name", "policy")} for w in before["watches"]]
        after = ledger.snapshot(args.root, run, specs)
        payload = ledger.receipt(before, after, args.tests)
    _save(args.out, ledger.encode(ledger.seal(payload, key)) + b"\n")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, OSError, TypeError, KeyError, AttributeError, RecursionError) as exc:
        print("receipt-guard:", ascii(str(exc)), file=sys.stderr)
        sys.exit(2)
    finally:
        try:
            sys.stdout.flush()
        except OSError as exc:
            # Avoid a second failed flush replacing exit 2 with 120 at shutdown.
            sys.stdout = None
            print("receipt-guard:", ascii(str(exc)), file=sys.stderr)
            sys.exit(2)
