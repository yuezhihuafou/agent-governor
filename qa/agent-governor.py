"""Standalone checks of documented observer and solver contracts."""
from itertools import product
import json
import os
from pathlib import Path
import random
import subprocess
import sys
from tempfile import TemporaryDirectory

from agent_governor import asof, budget, receipt
from tools.demo import render

RESULTS = Path(os.environ.get("GOVERNOR_RESULTS", "results"))


def cli(*args, rc):
    p = subprocess.run([sys.executable, "-B", "-m", "agent_governor", *args],
                       capture_output=True, timeout=15)
    assert p.returncode == rc, f"expected exit {rc}, got {p.returncode}"
    assert b"Traceback" not in p.stderr
    if rc == 2:
        assert p.stderr and not p.stdout
    else:
        assert not p.stderr
        data = json.loads(p.stdout.decode("utf-8"))
        assert data["verdict"] == ("BLOCK" if rc else "PASS")
        return data


def test_empty_brief():
    """空简报是结构不合格，CLI 返回 1 并列出缺层。"""
    with TemporaryDirectory() as tmp:
        brief = Path(tmp, "empty.md")
        brief.write_bytes(b"")
        assert any(f["code"] == "layer_order" for f in cli("preflight", brief, rc=1)["findings"])


def test_bom_brief():
    """中文 Markdown 首行的 UTF-8 BOM 不应吞掉有效的 L0 标题。"""
    with TemporaryDirectory() as tmp:
        brief = Path(tmp, "派工单.md")
        brief.write_bytes(b"\xef\xbb\xbf" + Path("examples/task.zh.md").read_bytes())
        data = cli("preflight", brief, rc=0)
        assert data["details"]["complete"] == list(range(6))


def test_bad_cli_inputs():
    """缺参数、坏 UTF-8、重复字段、浮点与超大 JSON 均返回 2，stdout 为空。"""
    cli("budget", rc=2)
    with TemporaryDirectory() as tmp:
        path = Path(tmp, "计划.json")
        for body in (b'\xff', b'{"a":0,"a":1}', b'{"n":1e999}', b' ' * (2**20 + 1)):
            path.write_bytes(body)
            cli("budget", path, rc=2)


def test_long_unicode_receipt():
    """长中文路径包含空格、引号、实体与标点时，快照和反引号声明可对齐。"""
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        before = receipt.snapshot(root)
        file = root / ("分层" * 30) / ("数据" * 30) / '输入 & "特殊"。<1>.md'
        file.parent.mkdir(parents=True)
        file.write_text("说明", encoding="utf-8")
        path = file.relative_to(root).as_posix()
        result = receipt.analyze(before, receipt.snapshot(root), f"新增 `{path}`。")
        assert not result["findings"]
        assert result["details"]["changes"] == [{"action": "added", "path": path}]


def test_report_byte_limit():
    """报告按 UTF-8 字节数检查 256 KiB，精确边界可读，多一字节拒绝。"""
    state = {"files": {}, "index": {}, "schema": 1}
    text = "测a" * 65536
    receipt.analyze(state, state, text)
    try:
        receipt.analyze(state, state, text + "!")
    except ValueError:
        return
    raise AssertionError("oversized receipt was accepted")


def test_skip_encoding():
    """不可读规则和超长普通文件分别记为编码与大小跳过，并返回阻断。"""
    with TemporaryDirectory() as tmp:
        Path(tmp, "AGENTS.md").write_bytes(b"\xff")
        Path(tmp, "超长.txt").write_bytes(b" " * (2**21 + 1))
        data = cli("sanitize", tmp, rc=1)
        assert {r["reason"] for r in data["details"]["skipped"]} == {"encoding", "oversized"}
        assert [r["code"] for r in data["findings"]] == ["unreadable_rule"]


def test_html_roundtrip():
    """渲染器将闭合标签及已有实体作为数据嵌入，JSON 回读逐字相同。"""
    metrics = json.loads((RESULTS / "v12_metrics.json").read_bytes())
    metrics["cases"][0]["title"] = "中文 &amp; </script><em>\u2028\"'</em>"
    page = render(metrics)
    payload = page.split('id="data">')[1].split("</script>")[0]
    assert "<" not in payload and json.loads(payload) == metrics


def test_clock_extremes():
    """偏移与本地时刻取 ±十亿毫秒，跨机余量保留精确整数。"""
    data = dict(offset_ms={"ref": [0, 0], "a": [10**9]*2, "b": [-10**9]*2},
                features=[dict(id="f", host="a", event=0, ready=10**9, deps=[])],
                decisions=[dict(id="d", host="b", at=-10**9, uses=["f"])])
    result = asof.analyze(data)["details"]["decisions"]["d"]
    assert result["margin_ms"] == [-4 * 10**9] * 2 and result["visible_count"] == 0


def test_clock_world_limit():
    """正好 4096 种时钟组合可枚举，4097 种由 CLI 明确拒绝。"""
    trace = json.loads(Path("examples/future.json").read_bytes())
    trace["offset_ms"]["worker"] = [0, 4095]
    assert asof.analyze(trace)["details"]["worlds"] == 4096
    trace["offset_ms"]["worker"][1] += 1
    with TemporaryDirectory() as tmp:
        p = Path(tmp, "trace.json")
        p.write_text(json.dumps(trace), encoding="utf-8")
        cli("asof", p, rc=2)


def test_budget_limit():
    """十二项百万权重改动保留精确总额，第十三项越界。"""
    keys = [f"k{i}" for i in range(13)]
    plan = dict(base=dict.fromkeys(keys, 0), changes=[],
                budgets=[dict(id="b", limit=10**6, weights=dict.fromkeys(keys, 10**6))])
    for key in keys:
        plan["changes"].append(dict(id=key, cost=1, delta={key: 10**6}))
    data = budget.analyze(dict(plan, changes=plan["changes"][:-1]))["details"]
    assert data["budgets"][0]["used"] == 12 * 10**12 and data["subsets"] == 4096
    try:
        budget.analyze(plan)
    except ValueError:
        return
    raise AssertionError("13 changes accepted")


def test_weighted_rollback_property():
    """固定种子生成增减混合计划，按正增量上界独立核算稳健撤回成本与并列数。"""
    rnd = random.Random(5202)
    for _ in range(40):
        keys = "abcdef"[:rnd.randint(1, 6)]
        weights = {k: rnd.randint(1, 5) for k in keys}
        changes = [dict(id=k, cost=rnd.randint(1, 4),
                        delta={k: rnd.choice([-2, -1, 1, 2, 3])}) for k in keys]
        slack = rnd.randrange(14)
        limit = 2 * sum(weights.values()) + slack
        plan = dict(base=dict.fromkeys(keys, 2), changes=changes,
                    budgets=[dict(id="cap", limit=limit, weights=weights)])
        candidates = []
        for cuts in product((False, True), repeat=len(keys)):
            worst = sum(weights[k] * max(0, c["delta"][k])
                        for k, c, cut in zip(keys, changes, cuts) if not cut)
            if worst <= slack:
                remove = [k for k, cut in zip(keys, cuts) if cut]
                candidates.append((sum(c["cost"] for c, cut in zip(changes, cuts) if cut),
                                   len(remove), remove))
        best = min(candidates)
        ties = sum(c[:2] == best[:2] for c in candidates)
        assert budget.analyze(plan)["details"]["rollback"]["all_subsets"] == dict(
            cost=best[0], remove=best[2], ties=ties)


def test_example_bundles():
    """三组固化证据的核验退出码及逐字节输出保持原样。"""
    for name in ("silence", "pool", "future"):
        for mode, rc in (("attack", 1), ("repair", 0)):
            root = RESULTS / name / mode
            p = subprocess.run([sys.executable, "-B", "-m", "agent_governor", "verify", root],
                               capture_output=True, timeout=15)
            assert p.returncode == rc and not p.stderr
            assert p.stdout == (root / "GOVERNOR_REPORT.json").read_bytes()


def test_cli_output_failure():
    """管道读端已关闭时，CLI 将输出错误报告为 2，不留解释器异常。"""
    reader, writer = os.pipe()
    os.close(reader)
    try:
        p = subprocess.run([sys.executable, "-B", "-m", "agent_governor", "preflight", "examples/task.md"],
                           stdout=writer, stderr=subprocess.PIPE, timeout=15)
    finally:
        os.close(writer)
    assert p.returncode == 2, f"expected exit 2, got {p.returncode}, stderr={p.stderr[:200]!r}"
    assert p.stderr.strip() and b"Traceback" not in p.stderr and b"Exception ignored" not in p.stderr
