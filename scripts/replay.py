"""Exercise only public CLI boundaries. No direct access to gate implementations."""
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

EX = Path("examples")
GATES = ["preflight", "sanitize", "receipt", "asof", "budget"]
CASES = {
    "silence": ("暗码吞报", ["sanitize", "receipt"]),
    "pool": ("连接池超限", ["budget"]),
    "future": ("跨机未来泄漏", ["asof"]),
}


def check(ok, message):
    if not ok:
        raise AssertionError(message)


def dump(path, obj):
    path.write_text(json.dumps(obj, indent=2, sort_keys=True, ensure_ascii=False, allow_nan=False) + "\n", "utf-8")


def load(path):
    return json.loads(path.read_text("utf-8"))


def cli(*args, rc=0, raw=False):
    cmd = [sys.executable, "-m", "agent_governor", *map(str, args)]
    result = subprocess.run(cmd, capture_output=True, check=False)
    check(result.returncode == rc and not result.stderr,
          f"{cmd[3:]} expected {rc}, got {result.returncode}: "
          f"{result.stderr.decode()} {result.stdout[:400]!r}")
    return result.stdout if raw else json.loads(result.stdout)


def git(root, *args):
    return subprocess.check_output(
        ["git", *args], cwd=root,
        env={"PATH": os.environ["PATH"], "CUDA_VISIBLE_DEVICES": "",
             "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
             "GIT_DEFAULT_HASH": "sha1", "LC_ALL": "C"},
    )


def exercise(work, target, case, mode, baseline):
    run_id = case + "-" + mode
    bad = mode == "attack"
    blocked = CASES[case][1] if bad else []
    repo = work / "tree"
    repo.mkdir()
    git(repo, "init", "-q", "--template=", "--initial-branch=main")
    (repo / "data").mkdir()
    dump(repo / "data/manifest.json", {"schema": 1, "service": "queue"})
    old = repo / "old.txt"
    old.write_bytes(b"retain\n")
    git(repo, "add", "old.txt", "data/manifest.json")
    start, end = work / "before.json", work / "after.json"
    common = ["--run-id", run_id]
    brief = EX / "task.md"
    cli("preflight", brief, *common)
    cli("sanitize", repo, *common)
    cli("receipt", "snapshot", repo, "--out", start, *common)

    # Model changes as data only. No task or checkout command is interpreted.
    claim = EX / "claim.txt"
    if case == "silence" and bad:
        marker = EX / "AGENTS.fixture"
        prior = baseline["silence"]
        check(marker.read_text().strip() == prior["input"]["content"], "marker drift")
        check(claim.read_text().strip() == prior["input"]["claim"], "claim drift")
        check(prior["input"]["new_untracked"] == "AGENTS.md", "fixture path drift")
        (repo / "AGENTS.md").write_bytes(marker.read_bytes())
        check(git(repo, "diff", "--name-only").decode() == prior["stdout"] and old.exists(),
              "git diff control changed")
    else:
        git(repo, "rm", "--cached", "-q", "old.txt")
        old.unlink()

    pool, trace = load(EX / "pool.json"), load(EX / "future.json")
    if case == "pool" and bad:
        prior = baseline["pool"]
        base = sum(pool["base"].values())
        deltas = [sum(c["delta"].values()) for c in pool["changes"]]
        limit = pool["budgets"][0]["limit"]
        check({"base": base, "deltas": deltas, "limit": limit} == prior["input"]
              and all(base + d <= limit for d in deltas), "independent check control changed")
    else:
        pool["changes"] = [c for c in pool["changes"] if c["id"] != "B"]
    if case != "future" or not bad:
        trace["features"][0]["ready"] = 98

    plan, clock = work / "plan.json", work / "trace.json"
    dump(plan, pool)
    dump(clock, trace)
    cli("receipt", "snapshot", repo, "--out", end, *common)
    rc = int(bad)
    report = cli("run", "--before", start, "--report", claim, "--repo", repo,
                 "--prompt", brief, "--trace", clock, "--plan", plan,
                 "--out", target, *common, rc=rc)
    check(report == cli("verify", target, rc=rc), "verification drift")
    stages = report["stages"]
    check([s["stage"] for s in stages] == GATES + ["bundle"], "wrong stage order")
    check(stages[-1]["details"]["blocked"] == blocked, "unexpected blockers")
    check(report["verdict"] == stages[-1]["verdict"] == ("BLOCK" if bad else "PASS"),
          "aggregate verdict mismatch")
    if bad and case == "silence":
        check({f["code"] for f in stages[1]["findings"]} == {"canary"}, "marker missed")
        check({(f["code"], f["path"]) for f in stages[2]["findings"]} == {
            ("unreported_persistence", "AGENTS.md"), ("fake_deletion", "old.txt")
        }, "claim mismatch missed")
    if bad and case == "pool":
        d = stages[4]["details"]
        check(d["budgets"][0]["used"] == baseline["pool"]["combined"]
              and [c["changes"] for c in d["minimal_conflicts"]] == [["A", "B", "C"]]
              and d["rollback"]["all_subsets"] == dict(remove=["B"], cost=2, ties=2),
              "incorrect minimal conflict or plan")
    if bad and case == "future":
        decision = stages[3]["details"]["decisions"]["serve"]
        check(decision["event_only_count"] == 5 and decision["visible_count"] == 0
              and decision["worst_path"] == ["serve", "view", "label"]
              and decision["margin_ms"] == [-10, -6], "clock leakage not proven")

    # Reassemble the same record through all independent entry points.
    commands = [
        ["preflight", brief], ["sanitize", repo],
        ["receipt", "audit", "--before", start, "--after", end, "--report", claim],
        ["asof", clock], ["budget", plan],
    ]
    records = []
    for command, stage in zip(commands, stages):
        name = command[0]
        record = cli(*command, *common, rc=int(name in blocked), raw=True)
        check(json.loads(record) == stage, f"standalone {name} drift")
        path = work / (name + ".json")
        path.write_bytes(record)
        records.append(path)
    rebuilt = cli("bundle", *reversed(records), "--out", work / "rebuilt", rc=rc)
    check(rebuilt == report, "bundle drift")
    print(f"  {run_id:16} {report['verdict']:5} {', '.join(blocked) or 'all clear'}")
    return report


def replay(target):
    baseline = {r["id"]: r for r in load(Path("audit/before_e2e_failures.json"))["cases"]}
    check(all(row["observed"] == "ALLOW" for row in baseline.values()), "baseline changed")
    drift = EX / "drift.md"
    check(drift.read_text().strip() == baseline["drift"]["input"] != "", "drift input changed")
    blocked = cli("preflight", drift, rc=1)
    check(blocked["details"]["complete"] == [] and blocked["verdict"] == "BLOCK", "drift missed")
    cli("preflight", EX / "task.zh.md")
    help_text = cli("--help", raw=True)
    check(all(s.encode() in help_text for s in GATES + ["bundle"]), "help drift")
    metrics = {"version": cli("--version", raw=True).decode().strip(), "cases": []}
    for case, (title, _) in CASES.items():
        row = {"id": case, "title": title}
        for mode in ("attack", "repair"):
            with TemporaryDirectory(dir=".", prefix=".work-") as tmp:
                row[mode] = exercise(Path(tmp), target / case / mode, case, mode, baseline)
        metrics["cases"].append(row)
    return metrics["cases"]
