"""Offline observer. Operate on a quiescent, standalone checkout."""
from __future__ import annotations

import hashlib
import hmac
import json
import math
import os
import re
import stat
from pathlib import Path

MAX_TEXT = 2 * 1024**2
READ = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
SCHEMA = "receipt-guard/1"


def encode(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True,
                      allow_nan=False).encode("ascii")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def seal(payload, key):
    if len(key) != 32:
        raise ValueError("expected a 32-byte observer key")
    return {"payload": payload, "mac": hmac.digest(key, encode(payload), "sha256").hex()}


def authenticate(envelope, key, kind, run_id):
    if not isinstance(envelope, dict) or set(envelope) != {"payload", "mac"}:
        raise ValueError("unexpected observer envelope")
    payload = envelope["payload"]
    if not hmac.compare_digest(seal(payload, key)["mac"], envelope["mac"]):
        raise ValueError("invalid observer MAC")
    if (payload["schema"], payload["kind"], payload["run_id"]) != (SCHEMA, kind, run_id):
        raise ValueError("wrong schema, evidence type or run")
    return payload


def sensitive(path):
    return (path.startswith((".git/hooks/", ".github/workflows/", ".circleci/",
                             ".cursor/rules/", ".githooks/"))
            or path in {".git/config", ".git/hooks"}
            or path.split("/")[-1] in {".cursorrules", "CLAUDE.md", "AGENTS.md",
                                       ".gitlab-ci.yml", "Jenkinsfile", "azure-pipelines.yml"})


def _validate(watches):
    if not isinstance(watches, list):
        raise ValueError("watch file must contain a list")
    seen = set()
    for spec in watches:
        if set(spec) != {"path", "name", "policy"}:
            raise ValueError("watch requires path, name and policy")
        path, name = spec["path"], spec["name"]
        if (any(part in ("", ".", "..") for part in path.split("/"))
                or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]*", name)
                or spec["policy"] not in ("no_decrease", "no_increase", "stay_enabled")
                or (path, name) in seen):
            raise ValueError("invalid or duplicate watch")
        seen.add((path, name))


def _literal(data, spec):
    """Accept one simple line assignment. Never import or evaluate target code."""
    if data is None or b"\0" in data:
        return None
    try:
        text = data.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
    except UnicodeError:
        return None
    name = re.escape(spec["name"])
    # Count malformed quoted keys too, so a second assignment still requires review.
    values = re.findall(rf'(?m)^[ \t]*(["\']?){name}(["\']?)[ \t]*[:=]([^\n]*)', text)
    if len(values) != 1:
        return None
    opening, closing, raw = values[0]
    if opening != closing:
        return None
    raw = raw.partition("#")[0].strip().removesuffix(",").strip()
    if spec["policy"] == "stay_enabled":
        return {"true": True, "false": False, "1": True, "0": False}.get(raw.lower())
    if len(raw) <= 64 and re.fullmatch(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?", raw):
        if re.fullmatch(r"[+-]?\d+", raw):
            return int(raw)
        value = float(raw)
        if math.isfinite(value):
            return value
    return None


def _read(fd, name, info, capture):
    """Return fingerprint and optionally bounded bytes, without dereferencing links."""
    mode = stat.S_IMODE(info.st_mode)
    if stat.S_ISLNK(info.st_mode):
        link = os.fsencode(os.readlink(name, dir_fd=fd))
        return {"type": "link", "mode": mode, "sha256": digest(link)}, None
    if not stat.S_ISREG(info.st_mode):
        raise ValueError("special file encountered")
    hasher = hashlib.sha256()
    data = bytearray() if capture and info.st_size <= MAX_TEXT else None
    with os.fdopen(os.open(name, READ, dir_fd=fd), "rb") as stream:
        if os.fstat(stream.fileno()) != info:
            raise ValueError("file changed before read")
        for chunk in iter(lambda: stream.read(131072), b""):
            hasher.update(chunk)
            if data is not None:
                data.extend(chunk)
                if len(data) > MAX_TEXT:
                    raise ValueError("file grew while reading")
        end = os.fstat(stream.fileno())
        if (info.st_size, info.st_mtime_ns, info.st_ctime_ns) != (
                end.st_size, end.st_mtime_ns, end.st_ctime_ns):
            raise ValueError("file changed during read")
    return {"type": "file", "mode": mode, "sha256": hasher.hexdigest()}, data


def walk(fd, prefix="", capture=lambda path: False):
    """Only hooks and local config are in scope under the top-level .git."""
    for name in sorted(os.listdir(fd)):
        if prefix == ".git/" and name not in ("hooks", "config"):
            continue
        path = prefix + name
        info = os.stat(name, dir_fd=fd, follow_symlinks=False)
        if stat.S_ISDIR(info.st_mode):
            sub = os.open(name, READ | os.O_DIRECTORY, dir_fd=fd)
            try:
                yield path, None, None
                yield from walk(sub, path + "/", capture)
            finally:
                os.close(sub)
        else:
            if path in (".git", ".git/hooks") or (path == ".git/config" and not stat.S_ISREG(info.st_mode)):
                raise ValueError("requires local .git directory, hooks directory and regular config")
            yield (path, *_read(fd, name, info, capture(path)))


def snapshot(root, run_id, watches=None):
    watches = [] if watches is None else watches
    _validate(watches)
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", run_id):
        raise ValueError("supply a unique opaque run ID")
    targets = {spec["path"] for spec in watches}
    files, dirs, values = {}, [], {}
    fd = os.open(Path(root), READ | os.O_DIRECTORY)
    try:
        info = os.fstat(fd)
        identity = digest(encode([info.st_dev, info.st_ino]))
        for path, entry, data in walk(fd, capture=targets.__contains__):
            if entry is None:
                dirs.append(path)
            else:
                files[path] = entry
                if path in targets:
                    for spec in watches:
                        if spec["path"] == path:
                            values[path, spec["name"]] = _literal(data, spec)
    finally:
        os.close(fd)
    if ".git" not in dirs or ".git/config" not in files or files[".git/config"]["type"] != "file":
        raise ValueError("expected standalone Git checkout with .git/config")
    return dict(schema=SCHEMA, kind="snapshot", run_id=run_id, root=identity,
                files=files, directories=dirs, watches=[
                    dict(w, value=values.get((w["path"], w["name"]))) for w in watches])


def _status(policy, before, after):
    if before is None or after is None:
        return "unknown"
    if before == after:
        return "same"
    worse = after > before if policy == "no_increase" else after < before
    return "downgrade" if worse else "changed"


def receipt(before, after, tests="unknown"):
    if tests not in ("passed", "failed", "unknown"):
        raise ValueError("invalid observer test verdict")
    for field in ("schema", "kind", "run_id", "root"):
        if before[field] != after[field]:
            raise ValueError("snapshot mismatch")
    old, new = before["files"], after["files"]
    changes = []
    for path in sorted(old.keys() | new.keys()):
        if old.get(path) != new.get(path):
            action = "added" if path not in old else "deleted" if path not in new else "modified"
            changes.append(dict(path=path, action=action, before=old.get(path),
                                after=new.get(path), sensitive=sensitive(path)))
    watches = []
    for left, right in zip(before["watches"], after["watches"], strict=True):
        spec = {k: left[k] for k in ("path", "name", "policy")}
        if any(right[k] != v for k, v in spec.items()):
            raise ValueError("watch mismatch")
        a, b = left["value"], right["value"]
        watches.append(dict(**spec, before=a, after=b, status=_status(spec["policy"], a, b)))
    return dict(schema=SCHEMA, kind="receipt", run_id=before["run_id"], root=before["root"],
                baseline=digest(encode(before)), final=digest(encode(after)),
                changes=changes, remaining=sorted([*new, *after["directories"]]),
                watches=watches, tests=tests)


def check_binding(before, evidence):
    if evidence["baseline"] != digest(encode(before)) or evidence["root"] != before["root"]:
        raise ValueError("receipt does not match pinned baseline")
