"""Wire format and fail-closed assembly. No timestamps, hostnames or absolute paths."""
import hashlib
import hmac
import json
import re
from pathlib import Path

from . import __version__

STAGES = ("preflight", "sanitize", "receipt", "asof", "budget")
REPORT = "GOVERNOR_REPORT.json"
MIB = 1024 ** 2
MAX_RECORD = 32 * MIB


def encode(obj) -> bytes:
    return (json.dumps(obj, sort_keys=True, ensure_ascii=False, allow_nan=False,
                       separators=(",", ":")) + "\n").encode("utf-8")


def digest(obj) -> str:
    return hashlib.sha256(encode(obj)).hexdigest()


def read(path: Path, limit=MIB) -> bytes:
    if path.is_symlink() or not path.is_file():
        raise ValueError("expected a regular input file")
    with path.open("rb") as stream:
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise ValueError(f"input exceeds {limit} bytes")
    return raw


def _unique(pairs):
    row = dict(pairs)
    if len(row) != len(pairs):
        raise ValueError("duplicate JSON field")
    return row


def _invalid(value):
    raise ValueError("expected integer JSON numbers")


def load(path: Path, limit=MIB) -> dict:
    obj = json.loads(read(path, limit).decode("utf-8"), object_pairs_hook=_unique,
                     parse_constant=_invalid, parse_float=_invalid)
    if not isinstance(obj, dict):
        raise ValueError("expected a JSON object")
    return obj


def _check_run(run_id):
    if not isinstance(run_id, str) or not re.fullmatch(r"[A-Za-z0-9._-]{1,80}", run_id):
        raise ValueError("expected a short run ID (letters, digits, dot, dash, underscore)")


def stage(name, result, run_id, inputs):
    _check_run(run_id)
    review = name == "receipt" and result["details"]["reviews"]
    return dict(stage=name, version=__version__, run_id=run_id, inputs=inputs,
                verdict="BLOCK" if result["findings"] else "REVIEW" if review else "PASS", **result)


def _seal(payload, key):
    envelope = dict(payload, sha256=digest(payload))
    if key is not None:
        if len(key) < 32:
            raise ValueError("observer key must be at least 32 bytes")
        envelope["hmac_sha256"] = hmac.digest(key, encode(payload), "sha256").hex()
    return envelope


def baseline(state, run_id, key=None):
    _check_run(run_id)
    return _seal(dict(version=__version__, run_id=run_id, snapshot=state), key)


def unpack(data, run_id, key=None):
    if "snapshot" not in data or not hmac.compare_digest(
        encode(data), encode(baseline(data["snapshot"], run_id, key))
    ):
        raise ValueError("snapshot digest, key, version or run ID mismatch")
    return data["snapshot"]


def _check_details(name, details, blocked):
    layouts = {
        "preflight": {"order": list, "complete": list},
        "sanitize": {"scanned": int, "reviews": list, "skipped": list},
        "receipt": {"changes": list, "reviews": list},
        "asof": {"decisions": dict, "worlds": int, "joint": dict},
        "budget": {"selected": list, "subsets": int, "budgets": list, "ok": bool,
                   "all_subsets_ok": bool, "minimal_conflicts": list, "rollback": dict},
    }
    schema = layouts[name]
    if details.keys() != schema.keys() or any(type(details[k]) is not t for k, t in schema.items()):
        raise ValueError(f"unexpected {name} details")
    if name == "receipt" and any(not isinstance(r, dict) or not isinstance(r.get("kind"), str)
                                 for r in details["reviews"]):
        raise ValueError("invalid receipt review")
    if name == "preflight" and not blocked:
        if details["complete"] != list(range(6)) or details["order"] != details["complete"]:
            raise ValueError("incomplete brief marked as passed")
    if name == "budget":
        if (blocked != bool(details["minimal_conflicts"]) or blocked == details["all_subsets_ok"]
                or (not details["ok"] and not blocked)):
            raise ValueError("budget summary contradicts findings")
    if name == "asof":
        visible = details["joint"].get("all_visible_worlds")
        if (not details["decisions"] or not 1 <= details["worlds"] <= 4096
                or type(visible) is not int or not 0 <= visible <= details["worlds"]
                or blocked == (visible == details["worlds"])):
            raise ValueError("clock summary contradicts findings")


def assemble(records, key=None):
    """Require exactly one consistent observation per gate, in any order."""
    fields = dict(preflight={"prompt"}, sanitize={"tree"}, receipt={"before", "after", "report"},
                  asof={"trace"}, budget={"plan"})
    by_name = {}
    for row in records:
        name = row.get("stage")
        if name not in STAGES or name in by_name:
            raise ValueError("unknown or duplicate stage")
        if row.keys() != {"stage", "version", "run_id", "inputs", "verdict", "details", "findings"}:
            raise ValueError("invalid stage fields")
        findings = row["findings"]
        inputs = row["inputs"]
        if (not isinstance(row["details"], dict) or not row["details"]
                or not isinstance(findings, list)
                or any(not isinstance(f, dict) or not isinstance(f.get("code"), str) for f in findings)
                or not isinstance(inputs, dict) or inputs.keys() != fields[name]
                or any(not isinstance(v, str) or not re.fullmatch("[a-f0-9]{64}", v)
                       for v in inputs.values())):
            raise ValueError("invalid stage result")
        _check_details(name, row["details"], bool(findings))
        expected = stage(name, dict(details=row["details"], findings=findings), row["run_id"], inputs)
        if row != expected:
            raise ValueError("stage version or verdict mismatch")
        by_name[name] = row
    if by_name.keys() != set(STAGES) or len({r["run_id"] for r in records}) != 1:
        raise ValueError("need all five stages from a single run")
    rows = [by_name[name] for name in STAGES]
    if by_name["sanitize"]["inputs"]["tree"] != by_name["receipt"]["inputs"]["after"]:
        raise ValueError("sanitize and receipt must describe the same final tree")
    run_id = rows[0]["run_id"]
    blocked = [row["stage"] for row in rows if row["verdict"] == "BLOCK"]
    evidence = {r["stage"]: digest(r) for r in rows}
    pending = [row["stage"] for row in rows if row["verdict"] == "REVIEW"]
    verdict = "BLOCK" if blocked else "REVIEW" if pending else "PASS"
    rows.append(dict(stage="bundle", verdict=verdict, findings=[],
                     details=dict(blocked=blocked, pending=pending, evidence=evidence)))
    return _seal(dict(version=__version__, run_id=run_id, verdict=verdict, stages=rows), key)


def _files(report):
    for row in report["stages"][:-1]:
        yield row["stage"] + ".json", encode(row)
    yield REPORT, encode(report)


def publish(report, folder: Path):
    """Only create a fresh directory. The report is the last file written."""
    if len(encode(report)) > MAX_RECORD:
        raise ValueError("evidence exceeds 32 MiB")
    folder.mkdir(parents=True, exist_ok=False)
    for name, data in _files(report):
        with (folder / name).open("xb") as stream:
            stream.write(data)


def verify(folder: Path, key=None):
    if folder.is_symlink():
        raise ValueError("expected a real bundle directory")
    records = [load(folder / (name + ".json"), MAX_RECORD) for name in STAGES]
    report = assemble(records, key)
    files = dict(_files(report))
    if set(files) != {p.name for p in folder.iterdir()}:
        raise ValueError("unexpected bundle contents")
    for name, data in files.items():
        if not hmac.compare_digest(read(folder / name, MAX_RECORD), data):
            raise ValueError(f"integrity check failed for {name}")
    return report
