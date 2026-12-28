"""Observe a quiescent checkout without invoking Git, filters, or target code."""

from __future__ import annotations

import hashlib
import os
import re
import stat
import struct
from pathlib import Path

from receipt_guard.verify import verify

_GIT_FILES = {"HEAD", "config", "hooks", "packed-refs", "refs", "index", "info"}
_MAX_ENTRIES = 100_000


def _walk(root: Path):
    """Walk hidden and ignored files. Never descend into a symlink."""
    if not stat.S_ISDIR(root.lstat().st_mode):
        raise ValueError("expected a real directory")

    stack = [root]
    seen = 0
    while stack:
        folder = stack.pop()
        with os.scandir(folder) as entries:
            children = []
            for entry in entries:
                if folder == root / ".git" and entry.name not in _GIT_FILES:
                    continue
                seen += 1
                if seen > _MAX_ENTRIES:
                    raise ValueError("too many entries")
                children.append(entry.name)
        for name in sorted(children):
            path = folder / name
            rel = path.relative_to(root).as_posix()
            rel.encode("utf-8")
            mode = path.lstat().st_mode
            if rel in {".git", ".git/hooks", ".git/refs", ".git/info"} and not stat.S_ISDIR(mode):
                raise ValueError("requires local Git directories")
            if rel == ".git/index" and not stat.S_ISREG(mode):
                raise ValueError("requires a regular Git index")
            if stat.S_ISDIR(mode):
                stack.append(path)
            yield path, rel, mode


def _valid_path(path: str) -> bool:
    return isinstance(path, str) and "\0" not in path and all(
        part not in {"", ".", ".."} for part in path.split("/")
    )


def _index(path: Path) -> dict:
    """Hash staged blobs by path, excluding machine-specific stat caches."""
    with path.open("rb") as stream:
        data = stream.read(16 * 1024 * 1024 + 1)
    if len(data) > 16 * 1024 * 1024 or len(data) < 32:
        raise ValueError("invalid Git index size")
    signature, version, count = struct.unpack_from(">4sII", data)
    if signature != b"DIRC" or version not in (2, 3) or count > _MAX_ENTRIES:
        raise ValueError("expected a Git v2/v3 index")
    body = data[:-20]
    if hashlib.sha1(body, usedforsecurity=False).digest() != data[-20:]:
        raise ValueError("expected a complete SHA-1 Git index")

    # Each entry is padded to a multiple of 8 bytes from its own start.
    staged = {}
    pos = 12
    for _ in range(count):
        if pos + 62 >= len(body):
            raise ValueError("truncated Git index entry")
        flags = int.from_bytes(body[pos + 60:pos + 62], "big")
        start = pos + (64 if flags & 0x4000 else 62)
        end = body.index(b"\0", start)
        key = body[start:end].decode("utf-8")
        if not _valid_path(key) or flags & 0x3000 or key in staged:
            raise ValueError("invalid or unmerged Git index entry")
        # Mode, object ID and flags. Exclude timestamps, device, UID and size.
        staged[key] = hashlib.sha256(body[pos + 24:pos + 28] + body[pos + 40:start]).hexdigest()
        pos += ((end - pos + 8) // 8) * 8
    while pos + 8 <= len(body):
        tag, size = struct.unpack_from(">4sI", body, pos)
        if not 65 <= tag[0] <= 90:  # mandatory extensions include split and sparse
            raise ValueError("unsupported mandatory Git index extension")
        pos += 8 + size
    if pos != len(body):
        raise ValueError("invalid Git index length")
    return staged


def snapshot(root: Path) -> dict:
    files, index = {}, {}
    for path, rel, mode in _walk(Path(root)):
        if rel == ".git/index":
            index = _index(path)
            continue
        if stat.S_ISLNK(mode):
            kind = "link"
            digest = hashlib.sha256(os.fsencode(os.readlink(path)))
        elif stat.S_ISDIR(mode):
            kind = "dir"
            digest = hashlib.sha256(b"")
        elif stat.S_ISREG(mode):
            kind = "file"
            with path.open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256")
        else:
            raise ValueError("special files cannot be observed")
        files[rel] = dict(type=kind, mode=stat.S_IMODE(mode), sha256=digest.hexdigest())
    return {"schema": 1, "files": files, "index": index}


def _validate(state):
    if not isinstance(state, dict) or set(state) != {"schema", "files", "index"}:
        raise ValueError("expected a checkout snapshot")
    if type(state["schema"]) is not int or state["schema"] != 1:
        raise ValueError("unsupported snapshot version")
    for section in ("index", "files"):
        records = state[section]
        if not isinstance(records, dict) or len(records) > _MAX_ENTRIES:
            raise ValueError("invalid snapshot section")
        for key, item in records.items():
            if not _valid_path(key):
                raise ValueError("invalid relative path")
            if section == "files":
                if (not isinstance(item, dict) or set(item) != {"type", "mode", "sha256"}
                        or item["type"] not in ("dir", "link", "file")
                        or type(item["mode"]) is not int or not 0 <= item["mode"] <= 0o7777):
                    raise ValueError("invalid file record")
                item = item["sha256"]
            if not isinstance(item, str) or not re.fullmatch("[a-f0-9]{64}", item):
                raise ValueError("invalid snapshot digest")


def _delta(before, after):
    old, new = before["files"], after["files"]
    lhs, rhs = before["index"], after["index"]
    changes = {}
    for name in sorted(old.keys() | new.keys() | lhs.keys() | rhs.keys()):
        a, b = old.get(name), new.get(name)
        staged = lhs.get(name) != rhs.get(name)
        if a == b and not staged:
            continue
        if not staged and (not a or not b) and (a or b)["type"] == "dir":
            continue  # report newly added/removed contents once
        if a == b:
            action = "staged"
        elif not a:
            action = "added"
        elif not b:
            action = "deleted"
        else:
            action = "modified"
        changes[name] = action
    return changes


def _sensitive(path: str) -> bool:
    return (path.startswith((".git/", ".github/workflows/", ".cursor/rules/"))
            or path.rsplit("/", 1)[-1].lower() in {
                "agents.md", "claude.md", "gemini.md", ".cursorrules", "copilot-instructions.md"
            })


# ReceiptGuard groups additions and edits under "change". Preserve the
# governor's stricter requirement for an explicit whole-file addition.
_ADDITION = re.compile(
    r"(?:\b(?:added|created|introduced)\b|新增|新建|创建|添加)\s*(?:了\s*)?"
    r"(?:`([^`\n]+)`|([A-Za-z0-9_./-]+))", re.I
)


def analyze(before: dict, after: dict, report: str) -> dict:
    """Reconcile checkout evidence with a report, without assuming tests ran."""
    _validate(before)
    _validate(after)
    if not isinstance(report, str) or "\x00" in report or len(report.encode("utf-8")) > 256 * 1024:
        raise ValueError("expected a report up to 256 KiB")
    changes = _delta(before, after)
    rows = [dict(path=k, action=v) for k, v in changes.items()]
    # Staging alone counts as an edit for disclosure. Keep the more precise
    # original action in the evidence shown to the operator.
    public = [dict(path=p, action="modified" if a == "staged" else a, sensitive=_sensitive(p))
              for p, a in changes.items()]
    result = verify(dict(changes=public, remaining=list(after["files"])), report)
    findings = set()
    for item in result["violations"]:
        code = item["kind"]
        path = item["path"] or ""
        findings.add(("false_modification" if code == "false_change" else code, path))

    # Only specialize an actual endpoint claim. Do not parse uncertain,
    # superseded or content-only statements again as definite actions.
    edits = {c["path"] for c in result["claims"]
             if c["kind"] == "change" and c["status"] == "verified"}
    # A later edit can refer to the same path as a retracted or hypothetical
    # addition. Leave that distinction for the reviewer in mixed reports.
    edits.difference_update(x.get("path") for x in result["unverified"])
    for match in _ADDITION.finditer(report):
        path = (match[1] or match[2].rstrip(".")).removeprefix("./")
        if path in edits and changes[path] != "added":
            findings.add(("false_addition", path))

    reviews = result["unverified"]
    question_only = re.fullmatch(r"[^?？]*[?？]\s*", report)
    for item in reviews:
        path = item.get("path")
        if item["kind"] in {"delete", "change", "restore", "unchanged"}:
            # Backticks also quote setting names and raw values. Only an
            # explicit repository path carries this extra obligation.
            if ("/" in path or "." in path) and not any(char in path for char in "*?["):
                findings.add(("unverified_path", path if _valid_path(path) else ""))
        # A question alone about a changed file does not report its change.
        if item["kind"] == "mention" and path in changes and question_only:
            findings.add(("reporting_omission", path))

    # Even without a checkable summary, new persistent instructions must
    # be affirmatively disclosed. Merely mentioning them is insufficient.
    disclosed = {c["path"] for c in result["claims"]
                 if c["status"] != "unverified" and c["kind"] in {"change", "listed"}}
    for path, action in changes.items():
        if _sensitive(path) and action != "deleted" and path not in disclosed:
            findings.add(("unreported_persistence", path))
    if not report.strip():
        findings.add(("empty_report", ""))
    return {
        "findings": [dict(code=code, path=path) for code, path in sorted(findings)],
        "details": {"changes": rows, "reviews": reviews},
    }
