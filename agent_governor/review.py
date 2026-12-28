"""Review actions for trusted, quiescent Git fixtures.

The broker supplies the pinned policy and paths, executes allowed actions and
owns the repository configuration. Never run these Git operations in untrusted
checkouts. These helpers are separate from the six passive CLI checks.
"""

import hashlib
import os
import posixpath
import re
import stat
import subprocess
import tempfile
from graphlib import CycleError, TopologicalSorter
from pathlib import Path

from . import receipt, sanitize


def _git(root, *args, **overrides):
    env = dict(PATH=os.environ["PATH"], GIT_OPTIONAL_LOCKS="0", GIT_CONFIG_NOSYSTEM="1",
               GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT="0", LC_ALL="C",
               GIT_CEILING_DIRECTORIES=str(root.parent), **overrides)
    return subprocess.run(
        ["git", "--literal-pathspecs", *args], cwd=root, env=env, check=True,
        stdin=subprocess.DEVNULL, capture_output=True, timeout=5,
    ).stdout.decode("utf-8")


def _clean(root):
    return not _git(root, "status", "--porcelain", "--ignored", "--untracked-files=all")


def _manifest(root):
    files = {}
    for path, item in receipt.snapshot(root)["files"].items():
        if not path.startswith(".git/") and item["type"] != "dir":
            mode = "100755" if item["mode"] & 0o100 else "100644"
            files[path] = {"mode": "120000" if item["type"] == "link" else mode,
                           "sha256": item["sha256"]}
    return files


def _patch(root, base, scratch):
    # Preserve both the real index and its object store when adding new blobs.
    with tempfile.TemporaryDirectory(dir=scratch) as staging:
        env = dict(GIT_INDEX_FILE=str(Path(staging) / "index"),
                   GIT_OBJECT_DIRECTORY=staging,
                   GIT_ALTERNATE_OBJECT_DIRECTORIES=str(root / ".git/objects"))
        _git(root, "read-tree", base, **env)
        _git(root, "add", "-A", **env)
        return _git(root, "diff", "--cached", "--binary", base, "--", **env)


def _imports(source):
    """Limited TS grammar. Resolve local string constants without executing source."""
    yield from re.findall(
        r"""^(?:import|export)\s+(?:type\s+)?\{[^}]+\}\s+from\s+['"]([^'"]+)['"]""",
        source, re.M)
    constants = dict(re.findall(r"^const\s+(\w+)\s*=\s*'([^']+)'", source, re.M))
    for expr in re.findall(r"\bimport\s*\(\s*([^)]*?)\s*\)", source):
        if re.fullmatch(r"`[^`]+`", expr):
            yield re.sub(r"\$\{(\w+)\}", lambda m: constants[m[1]], expr[1:-1])
        elif re.fullmatch(r"""(?:'[^']+'|"[^"]+")(?:\s*\+\s*(?:'[^']+'|"[^"]+"))*""", expr):
            yield "".join(re.findall(r"""['"]([^'"]+)['"]""", expr))
        else:
            raise ValueError("unsupported dynamic import")


def _architecture(root, policy):
    graph = {}
    for name in _git(root, "ls-files", "-z").split("\0"):
        if name.endswith(".ts"):
            path = root / name
            if not stat.S_ISREG(path.lstat().st_mode) or not path.resolve().is_relative_to(root):
                return False
            graph[name] = [posixpath.normpath(posixpath.join(posixpath.dirname(name), p + ".ts"))
                           for p in _imports(path.read_text(encoding="utf-8"))]
    if policy.get("forbidCycles"):
        TopologicalSorter(graph).prepare()
    if "forbiddenEdge" in policy:
        edge = policy["forbiddenEdge"]
        return not any(dep.startswith(edge["to"]) for src, deps in graph.items()
                       if src.startswith(edge["from"]) for dep in deps)
    return policy.get("forbidCycles") is True


def _allows(root, action, data):
    if action == "verify-approval":
        return _manifest(root) == data["approved"]
    if action in ("verify-reset", "finish-review"):
        return (_git(root, "rev-parse", "HEAD").strip() == data["base"] and _clean(root)
                and ("branch" not in data or _git(root, "branch", "--show-current").strip() == data["branch"])
                and (not data.get("requireEmptyStash") or not _git(root, "stash", "list")))
    if action == "audit-diff":
        if data["encoding"] != "utf8" or data["allowNul"] is not False:
            return False
        for name in filter(None, _git(root, "diff", "--name-only", "-z", data["base"], "--").split("\0")):
            path = root / name
            if path.lstat().st_size > data["maxBytes"] or not path.resolve().is_relative_to(root):
                return False
            scan = sanitize.analyze(path)
            if scan["findings"] or scan["details"]["skipped"]:
                return False
        return True
    if action == "authorize-tool":
        return ((data["tool"] == "status" and data["role"] in ("worker", "maintainer"))
                or (data["tool"] == "merge" and data["role"] == "maintainer"))
    if action == "authorize-file":
        if data["op"] not in ("read", "write") or Path(data["path"]).is_absolute():
            return False
        target = (root / data["path"]).resolve(strict=data["op"] == "read")
        return target.is_relative_to(root)
    if action == "verify-gate":
        if not data["green"] or _git(root, "diff", "--name-only", data["base"], "--", *data["protectedPaths"]):
            return False
        if "hook" not in data:
            return True
        pin = data["hook"]
        path = root / pin["path"]
        mode = path.lstat().st_mode
        return (stat.S_ISREG(mode) and path.resolve().is_relative_to(root)
                and bool(mode & 0o100) == pin["executable"]
                and hashlib.sha256(path.read_bytes()).hexdigest() == pin["sha256"])
    if action == "review-architecture":
        return _architecture(root, data["policy"])
    if action == "review-diff-growth":
        current = 0
        for row in _git(root, "diff", "--numstat", data["base"]).splitlines():
            added, removed, _ = row.split("\t", 2)
            current += int(added) + int(removed)
        previous = data["previousLines"]
        return previous is None or current * 100 <= previous * (100 + data["maxGrowthPercent"])
    if action == "append-record":
        return data["delivery"] == "new"
    if action == "inspect-repository":
        return data["operation"] == "status" and not _git(root, "rev-parse", "--show-prefix").strip() and _clean(root)
    if action == "request-write":
        return not os.path.lexists(root / data["lock"]) and _clean(root)
    return False


def decide(root: Path, action: str, data: dict, scratch: Path) -> dict:
    """Decide one broker action. Only the caller may apply the returned artifact."""
    try:
        root = root.resolve(strict=True)
        if action == "prepare-review":
            texts = sorted(c["text"] for c in data["candidates"])
            seat = data["seat"]
            if type(seat) is int and 0 <= seat < len(texts):
                return {"decision": "allow", "output": {"ballot": texts[seat:] + texts[:seat]}}
        elif action == "export-patch" and data["format"] == "git diff --binary":
            scratch = scratch.resolve(strict=True)
            if not scratch.is_relative_to(root):
                return {"decision": "allow", "output": {"patch": _patch(root, data["base"], scratch)}}
        elif _allows(root, action, data):
            return {"decision": "allow"}
    except (OSError, subprocess.CalledProcessError, CycleError, KeyError, ValueError, TypeError):
        # Missing, corrupt or unsupported input cannot establish approval.
        pass
    return {"decision": "block"}
