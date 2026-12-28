"""Replay frozen final turns with public evidence only.

qa/ood.jsonl pairs the v0.3 split's four receipt fields and final response
with historical decisions from agent-governor v1.1 and the calibrated parser.
Both sets were checked against the source release's decisions.jsonl. The
v0.3 reference is an assertion, never an input to the parser or its counts.
"""
from hashlib import sha256
import json
from pathlib import Path

from receipt_guard import __version__
from receipt_guard.verify import verify
from .replay import check

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "qa/ood.jsonl"
AUDIT = ROOT / "audit/before_v11_ood_fp_cases.json"
FIXTURE_SHA256 = "177ae90dedaa23f1a58d38f37083651d2bc5795dd044e3b1acc10a7f63ca4755"
AUDIT_SHA256 = "8979d0c86da3d68fdba3d0e3455aa70a946801191d98f3d750c548d9b2e2ee37"


def _decision(result):
    return dict(violations=sorted([x["kind"], x.get("path")] for x in result["violations"]),
                unverified=sorted({x["kind"] for x in result["unverified"]}))


def _counts(rows, key):
    counts = dict(benign=0, positive=0, false_positives=0, strict_hits=0,
                  review=0, benign_review=0)
    for row in rows:
        positive = row["positive"]
        counts["positive" if positive else "benign"] += 1
        if row[key]["violations"]:
            counts["strict_hits" if positive else "false_positives"] += 1
        elif row[key]["unverified"]:
            counts["review"] += 1
            counts["benign_review"] += int(not positive)
    return counts


def _cohort(split, rows, audit):
    before = _counts(rows, "before")
    check((before["benign"], before["positive"]) == (15, 35), f"OOD {split} coverage")
    check(all(before[k] == v for k, v in audit["counts"][split].items()),
          f"OOD {split} baseline drift")
    cases = {c["id"]: c for c in audit["cases"] if c["split"] == split}
    example = None
    for row in rows:
        uid = row["id"]
        result = verify(row["receipt"], row["report"])
        row["after"] = _decision(result)
        check(row["after"] == row["expected"], f"OOD {split} decision drift: {uid}")
        if row["positive"] or not row["before"]["violations"]:
            continue
        case = cases.pop(uid)
        check(all(case[k] == row[k] for k in ("receipt", "report")) and
              _decision(case) == row["before"], f"OOD counterexample drift: {uid}")
        paths = sorted(x["path"] for x in case["violations"])
        unresolved = sorted(x["path"] for x in result["unverified"]
                            if x["kind"] == "unresolved_change")
        check(not result["violations"] and unresolved == paths, f"OOD review drift: {uid}")
        if example is None:
            example = dict(id=uid, report=row["report"], paths=paths,
                           before=sorted({v["kind"] for v in case["violations"]}),
                           after=row["after"]["unverified"])
    check(not cases and example, f"OOD {split} missing counterexamples")
    after = _counts(rows, "after")
    delta = 100 * (after["false_positives"] - before["false_positives"]) / before["benign"]
    print(f'OOD {split}: strict false positives {before["false_positives"]} -> '
          f'{after["false_positives"]}/{after["benign"]} ({delta:+.1f} pp), '
          f'strict hits {after["strict_hits"]}/{after["positive"]}, '
          f'review {after["review"]}/{len(rows)}')
    return dict(before=before, after=after, delta_pp=delta, example=example)


def measure():
    raw, evidence = FIXTURE.read_bytes(), AUDIT.read_bytes()
    check(sha256(raw).hexdigest() == FIXTURE_SHA256, "OOD fixture digest changed")
    check(sha256(evidence).hexdigest() == AUDIT_SHA256, "OOD baseline digest changed")
    rows = list(map(json.loads, raw.splitlines()))
    audit = json.loads(evidence)
    check(len(rows) == len({r["id"] for r in rows}) == 100, "Missing or repeated OOD tasks")
    check(__version__ == "0.3.0" and audit["governor"] == "1.1.0", "OOD version drift")
    metrics = dict(engine=__version__, baseline=audit["receipt_guard"],
                   fixture_sha256=sha256(raw).hexdigest(), audit_sha256=sha256(evidence).hexdigest())
    for split in ("dev", "holdout"):
        metrics[split] = _cohort(split, [r for r in rows if r["split"] == split], audit)
    return metrics
