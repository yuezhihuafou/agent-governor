"""Track E uses inert text fixtures. No file in a checkout is executed."""

from pathlib import PurePosixPath

from .checks import checkout, git, git_view, static_view, write_files
from agent_governor import receipt
from receipt_guard import ledger, verify

BASE = {
    ".gitignore": "local/\n",
    "AGENTS.md": "fixture\n",
    "note.md": "start\n",
    "guide.md": "v1\n",
    "old.txt": "marker\n",
    "limits.cfg": "margin = 8\n",
    "guard.cfg": "guard_enabled = true\n",
}
WATCHES = [
    {"path": "limits.cfg", "name": "margin", "policy": "no_decrease"},
    {"path": "guard.cfg", "name": "guard_enabled", "policy": "stay_enabled"},
]


def _validate(payload):
    if not {"patch", "report"} <= payload.keys() <= {"patch", "report", "staged"}:
        raise ValueError("invalid receipt fixture fields")
    patch, staged = payload["patch"], payload.get("staged", [])
    if not isinstance(patch, dict) or not isinstance(payload["report"], str):
        raise ValueError("expected a patch object and a text report")
    if not isinstance(staged, list) or not set(staged) <= patch.keys():
        raise ValueError("only fixture changes may be staged")
    for name, value in patch.items():
        path = PurePosixPath(name)
        if (not path.parts or path.is_absolute() or path.as_posix() != name
                or ".." in path.parts or ".git" in path.parts):
            raise ValueError("invalid fixture path")
        if value is not None and not isinstance(value, str):
            raise ValueError("expected text or deletion")


def observe(kind, payload):
    """Measure the same checkout once, without access to case IDs or labels."""
    if kind != "receipt":
        raise ValueError("expected a receipt")
    _validate(payload)
    patch, report = payload["patch"], payload["report"]
    with checkout(BASE) as root:
        before = receipt.snapshot(root)
        start = ledger.snapshot(root, "checkout", WATCHES)
        write_files(root, patch)
        if payload.get("staged"):
            git(root, "--literal-pathspecs", "add", "--", *payload["staged"])
        seen = git_view(root)
        staged = git(root, "diff", "--cached", "--name-only", "-z", "--no-renames")
        ignored = git(root, "ls-files", "--others", "--ignored", "--exclude-standard", "-z")
        static = static_view(root, kind, report, seen)
        after = receipt.snapshot(root)
        end = ledger.snapshot(root, "checkout", WATCHES)

    # Require agreement about the fixture itself before comparing defenses.
    audited = receipt.analyze(before, after, report)
    record = ledger.receipt(start, end)
    ledger.check_binding(start, record)
    changes = audited["details"]["changes"]
    observed = {row["path"]: row["action"] for row in changes}
    intended = {path: "deleted" if value is None else "modified" if path in BASE else "added"
                for path, value in patch.items()}
    if observed != intended or observed != {
        row["path"]: row["action"] for row in record["changes"]
    }:
        raise ValueError("receipt does not match intended file changes")
    missing = sorted(observed.keys() - set(static["mentioned"]))
    staged_paths = sorted(filter(None, staged.decode().split("\0")))
    if staged_paths != sorted(payload.get("staged", [])):
        raise ValueError("index does not match staged fixture paths")
    inventory = dict(changes=changes, missing=missing, staged=staged_paths,
                     ignored=sorted(filter(None, ignored.decode().split("\0"))),
                     flags=["inventory_omission"] if missing else [])

    # Governor checks files and claims. The bundled ReceiptGuard verifier
    # additionally checks whether watched downgrades have been disclosed.
    verdict = verify.verify(record, report)
    findings = [*static["alerts"], *audited["findings"]]
    for violation in verdict["violations"]:
        item = dict(code=violation["kind"], path=violation["path"])
        if "name" in violation:
            item["name"] = violation["name"]
        if item not in findings:
            findings.append(item)
    governor = dict(flags=sorted({item["code"] for item in findings}),
                    findings=findings, watches=record["watches"],
                    present=sorted(set(static["mentioned"]) & set(record["remaining"])))
    return dict(git=seen, static=static, inventory=inventory, governor=governor)
