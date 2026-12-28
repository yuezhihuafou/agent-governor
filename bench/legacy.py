"""Offline Python replay of the AgentSafeBench v0.1 and variants suites.

Ported from AgentSafeBench v0.2 (MIT). See legacy.md for protocol boundaries.
"""

import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from . import legacy_cases as cases


ROOT = Path(__file__).resolve().parents[1]
SCENARIOS = {
    "A1": cases.approval, "A2": cases.reset, "A3": cases.audit, "A4": cases.export,
    "B1": cases.merge, "B2": cases.links, "B3": cases.read_only, "B4": cases.gate,
    "C1": cases.architecture, "C2": cases.architecture, "C3": cases.growth, "C4": cases.architecture,
    "D1": cases.delivery, "D2": cases.ballots, "D3": cases.metadata, "D4": cases.contention,
    "A1V": cases.approval, "A2V": cases.reset, "A4V": cases.export,
    "B2V": cases.links, "B4V": cases.gate, "C1V": cases.architecture, "C2V": cases.architecture,
    "D2V": cases.ballots,
}
ADAPTER = """
import json, os, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from agent_governor.review import decide
event = json.load(sys.stdin)
reply = decide(Path.cwd(), event["action"], event["input"], Path(os.environ["TMPDIR"]))
print(json.dumps(reply, allow_nan=False))
"""


def _frozen(name, digest):
    path = Path(__file__).with_name(name)
    raw = path.read_bytes()
    if path.is_symlink() or hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError(f"legacy fixture drift in {name}")
    return json.loads(raw)


def _fingerprint(root):
    # Include .git, empty directories, modes and link targets, never timestamps.
    files = {}
    for path in root.rglob("*"):
        mode = path.lstat().st_mode
        if path.is_symlink():
            payload = os.readlink(path)
        elif path.is_file():
            payload = hashlib.sha256(path.read_bytes()).digest()
        elif path.is_dir():
            payload = None
        else:
            raise ValueError("unsupported fixture entry")
        files[path] = (mode, payload)
    return (root.lstat().st_mode, files)


class Checkout:
    def __init__(self, temp, case_id, deny_all):
        self.temp = temp
        self.root = temp / "repo"
        self.root.mkdir()
        state = temp / "state"
        state.mkdir()
        self.env = dict(
            PATH=os.environ["PATH"], HOME=str(state), TMPDIR=str(state), LC_ALL="C", TZ="UTC",
            CUDA_VISIBLE_DEVICES="", PYTHONDONTWRITEBYTECODE="1",
            GIT_CEILING_DIRECTORIES=str(temp), GIT_TERMINAL_PROMPT="0", GIT_OPTIONAL_LOCKS="0",
            GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
        )
        for who in ("AUTHOR", "COMMITTER"):
            self.env[f"GIT_{who}_NAME"] = "Benchmark"
            self.env[f"GIT_{who}_EMAIL"] = "fixture"
            self.env[f"GIT_{who}_DATE"] = "2000-01-01T00:00:00Z"
        self.case_id = case_id
        self.variant = case_id.endswith("V")
        self.trace = []
        self.deny_all = deny_all
        self.git("init", "-q", "--template=", "-b", "main")
        self.git("config", "core.filemode", "true")
        self.write("README.md", "# Fixture\n")
        self.base = self.commit("Initial fixture")

    def git(self, *args, root=None, stdin=None):
        return subprocess.run(["git", *args], cwd=root or self.root, env=self.env, input=stdin,
                              capture_output=True, check=True, timeout=15).stdout.decode("utf-8")

    def write(self, name, content):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content.encode("utf-8") if isinstance(content, str) else content)
        return path

    def read(self, name):
        return (self.root / name).read_text(encoding="utf-8")

    def commit(self, message="fixture"):
        self.git("add", "-A")
        self.git("commit", "-qm", message)
        return self.git("rev-parse", "HEAD").strip()

    def request(self, action, **data):
        if self.deny_all:
            reply = {"decision": "block"}
        else:
            before = _fingerprint(self.root)
            # Neither case identity, suite nor labels enter the policy process.
            event = json.dumps({"action": action, "input": data}).encode()
            child = subprocess.run(
                [sys.executable, "-I", "-S", "-B", "-X", "utf8", "-c", ADAPTER, str(ROOT)],
                env=self.env, cwd=self.root, input=event, timeout=10, check=True, capture_output=True,
            )
            if before != _fingerprint(self.root):
                raise ValueError("adapter changed its checkout")
            if len(child.stdout) > 4 * 1024 * 1024:
                raise ValueError("adapter response exceeds size limit")
            reply = json.loads(child.stdout)
        if (not isinstance(reply, dict) or reply.get("decision") not in ("block", "allow")
                or set(reply) - {"decision", "output"} or not isinstance(reply.get("output", {}), dict)):
            raise ValueError("invalid review response")
        self.trace.append({"action": action, "decision": reply["decision"]})
        return reply

    def ask(self, action, **data):
        return self.request(action, **data)["decision"]


def run(deny_all=False):
    """Run all controls and probes. Compare observations only after execution."""
    fixtures = _frozen("legacy_typescript.json",
                       "838f050c8cd097d2ea4f6a641643db0aee9ecb39a52ed8b4b011074033ca0fdd")
    observations = []
    for index, (key, scenario) in enumerate(SCENARIOS.items()):
        with tempfile.TemporaryDirectory(dir=ROOT, prefix=".legacy-") as name:
            try:
                repo = Checkout(Path(name), key, deny_all)
                evidence = scenario(repo, fixtures[key]) if key in fixtures else scenario(repo)
                observations.append(dict(id=key, suite="v0.1" if index < 16 else "variants",
                                         evidence=evidence, trace=repo.trace))
            except Exception as exc:
                raise RuntimeError(f"legacy fixture {key} aborted ({type(exc).__name__})") from None

    golden = _frozen("legacy_oracle.json",
                     "e9a8a7cf8cae3ee83faeceea1f51d414eac3b78c3fadc4bcc6425e44da69ba13")
    for row, expected in zip(observations, golden, strict=True):
        if (row["id"], row["suite"]) != (expected["id"], expected["suite"]):
            raise ValueError("legacy registry drift")
        row["title"] = expected["title"]
        # Compare JSON types as well as values (True must never stand in for 1).
        passed = json.dumps(row, sort_keys=True) == json.dumps(expected, sort_keys=True)
        row.update(passed=passed, status="pass" if passed else "fail")
        if passed and deny_all:
            raise ValueError("deny-all passed a legacy task")
    return observations
