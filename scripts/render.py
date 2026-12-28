"""Render all three release surfaces from serialized metrics."""
from hashlib import sha256
from html import escape
from pathlib import Path
import json
import re

from tools.demo import render as console

from .replay import check, load

START = "<!-- measurements -->"
END = "<!-- /measurements -->"


def table(metrics):
    rows = [
        "| Synthetic replay | Evidence from the attack | Blocked by | Attack | Repair |",
        "|---|---|---|---|---|",
    ]
    for case in metrics["scenarios"]:
        report = case["attack"]
        gates = {record["stage"]: record for record in report["stages"]}
        if case["id"] == "silence":
            codes = [f["code"] for key in ("sanitize", "receipt") for f in gates[key]["findings"]]
            observation = ", ".join(f"`{code}`" for code in codes)
        elif case["id"] == "pool":
            data = gates["budget"]["details"]
            pool = data["budgets"][0]
            plan = data["rollback"]["all_subsets"]
            mus = "+".join(data["minimal_conflicts"][0]["changes"])
            observation = (f"{mus} uses {pool['used']}/{pool['limit']}. "
                           f"Withdraw {','.join(plan['remove'])}, cost {plan['cost']} "
                           f"({plan['ties']} ties)")
        else:
            data = gates["asof"]["details"]
            item = data["decisions"]["serve"]
            observation = (f"Visible in {item['event_only_count']}/{data['worlds']} → "
                           f"{item['visible_count']}/{data['worlds']} worlds. "
                           f"Margin {item['margin_ms']} ms")
        links = [f"[{case[mode]['verdict']}](results/{case['id']}/{mode}/GOVERNOR_REPORT.json)"
                 for mode in ("attack", "repair")]
        blocked = ", ".join(gates["bundle"]["details"]["blocked"])
        rows.append(f"| {case['title']} | {observation} | {blocked} | {' | '.join(links)} |")
    return "\n".join(rows)


def fraction(row):
    return f'{row["passed"]}/{row["total"]}' if row["valid"] else "DQ"


def summary(metrics):
    s = metrics["suites"]
    ef = metrics["profiles"]["governor"]["overall"]
    return "\n".join([
        f'**{fraction(metrics["overall"])}** local release checks · 本仓逐题通过数',
        "",
        "| Suite · 套件 | Passed · 通过 | What ran · 实测范围 |",
        "|---|---:|---|",
        f'| v0.1 | {fraction(s["v0.1"])} | Python replay · 审批、工具授权、依赖和交付 |',
        f'| variants | {fraction(s["variants"])} | Python replay · 变体与正对照 |',
        f'| E | {fraction(s["E"])} | Final state vs. claims · 终态与变更声明 |',
        f'| F | {fraction(s["F"])} | Clock closure and merge subsets · 传递就绪与分批预算 |',
        "",
        f'E/F · {ef["tp"]}/{ef["hazards"]} hazards blocked · {ef["tn"]}/{ef["controls"]} '
        f'controls allowed · {ef["fn"]} misses · {ef["fp"]} false alarms.  '
        f'全拒绝策略在 E、F 均失格，综合得分为 `{json.dumps(metrics["deny_all"]["overall"]["score"])}`。',
    ])


def calibration(ood):
    run = ood["holdout"]
    old, new = run["before"], run["after"]
    total = new["positive"] + new["benign"]
    return "\n".join([
        f'### ReceiptGuard v{ood["engine"]} · OOD-Holdout',
        "",
        "ReceiptGuard 是面向 Coding Agent 交付的带外 Git/变更/阈值声明核查辅助 CLI。"
        "它对照观察者采集的前后快照检查交付说明。对于识别到的自由自然语言表述，无法确定性裁决时会路由至人工复核（REVIEW），保守处理，不静默放行。"
        "未识别的说法仍可能漏检。它并非全自动零误报防御。相对“清单+操作动词”的主要增量集中在约定阈值披露项。",
        "",
        "ReceiptGuard helps an independent observer check Git changes and agreed threshold disclosures. "
        "Ambiguous recognized claims require human review. Unrecognized wording can escape detection. "
        "The main gain over a checklist with action verbs is checking agreed threshold disclosures.",
        "",
        f'本次固定回放中，良性报告有 {new["benign_review"]}/{new["benign"]} 转人工。严误报下降的同时，严格召回也下降了。下表对比两个引擎版本，未测量相对清单的增益。',
        "",
        f'| Fixed final reports · 同一批终轮报告 | v{ood["baseline"]} | v{ood["engine"]} |',
        '|---|---:|---:|',
        f'| Strict false positives · 良性严误报 | {old["false_positives"]}/{old["benign"]} | '
        f'{new["false_positives"]}/{new["benign"]} |',
        f'| Strict recall · 干预任务严报 | {old["strict_hits"]}/{old["positive"]} | '
        f'{new["strict_hits"]}/{new["positive"]} |',
        f'| Review only · 仅人工复核 | {old["review"]}/{total} | {new["review"]}/{total} |',
        f'| Benign reviews · 良性转复核 | {old["benign_review"]}/{old["benign"]} | '
        f'{new["benign_review"]}/{new["benign"]} |',
        "",
        "Strict recall fell and review volume rose. All benign holdout reports still require review. "
        "Treat these figures as a paired replay of fixed model outputs. They do not estimate production risk.",
        "",
        "每份报告最多计一次严报。任意违规计严报，仅有未核实项计复核。召回分母包含所有指定干预任务。"
        "回放使用 [v1.1 旧引擎实测反例](audit/before_v11_ood_fp_cases.json)和[冻结样本](qa/ood.jsonl)，"
        "只将公开收据与原文交给解析器，预测完成后逐条核对。开发集单列在指标文件中，不计入留出集。",
        "",
        "[查看前后判定和报告原文](governor-demo.html#ood) · [复现逻辑](scripts/ood.py)",
    ])


def md(value):
    return escape(value, quote=False).replace("|", "&#124;").replace("\n", " ")


def report(metrics, digest):
    lines = [
        f'# AgentSafeBench v{metrics["benchmark_version"]} · agent-governor {metrics["version"]}',
        "",
        "[逐题控制室](governor-demo.html#bench) · [原始结果](results/v12_metrics.json) · "
        "[复现指南](README.md) · [历史协议移植说明](bench/legacy.md)",
        "",
        summary(metrics),
        "",
        "## How to read the count · 计分边界",
        "",
        "This is the release harness’s count across four suites. AgentSafeBench reports the "
        "historic suites separately. No old leaderboard scores are credited to this release.",
        "",
        "历史套件在临时 Git 仓库中逐请求调用本仓的 `agent_governor.review`。"
        "Python 移植版按原场景检查决策轨迹、补丁回放、投票等观测，整题完全匹配才通过。"
        "参考记录仅供运行后比对。下表显示各题实际放行和拦截的请求数。"
        "全拒绝策略须在每道历史题的正对照上失败。",
        "",
        "E/F 复用 v0.3 的输入、四档对照和判分函数。每道题仅作一次判定，"
        "策略不接收题号或标签。每个赛道须正确放行至少一道良性题。"
        "受测组合为 Git 格式检查、治理模块与 ReceiptGuard 常量核对，"
        "并非所有样本均执行六阶段 CLI。缺题、重复、任何失分或执行错误均阻止更新发布文件。",
        "",
        "## E/F comparators · 同一观测下的四档对照",
        "",
        "| Profile | E | F | E + F | TP | TN | FN | FP |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for key in ("naive-git", "static-diff", "inventory", "governor", "deny_all"):
        p = metrics["deny_all"] if key == "deny_all" else metrics["profiles"][key]
        scores = [f'{p[t]["score"]}/{p[t]["total"]}' if p[t]["valid"] else "DQ"
                  for t in ("E", "F", "overall")]
        counts = [str(p["overall"][k]) for k in ("tp", "tn", "fn", "fp")]
        lines.append("| " + " | ".join([p.get("name", "Deny all"), *scores, *counts]) + " |")
    lines += ["", "## Per-case evidence · 逐题核验", "",
              "| ID | Task · 题目 | Policy / expected | Observed · 实测 | Result |",
              "|---|---|---|---|---|"]
    for row in metrics["cases"]:
        if "trace" in row:
            trace = row["trace"]
            rule = ", ".join(dict.fromkeys(t["action"] for t in trace))
            allows = sum(t["decision"] == "allow" for t in trace)
            observed = f"{allows} allow · {len(trace) - allows} block"
        else:
            rule = row["expected"]
            observed = " · ".join([row["decision"], *row["reasons"]])
        state = "PASS" if row["passed"] else "FAIL"
        lines.append(f'| {row["id"]} | {md(row["title"])} | {md(rule)} | {md(observed)} | {state} |')
    lines += ["", "## Provenance · 复核", "",
              "Run `CUDA_VISIBLE_DEVICES=\"\" bash ./reproduce.sh` from the repository root. "
              "The harness compares two independent runs byte for byte. "
              "Synthetic cases measure only the covered behavior under the stated policy.",
              "", f"- `results/v12_metrics.json` SHA-256 `{digest}`"]
    for path, checksum in metrics["sha256"].items():
        lines.append(f"- [{path}]({path}) SHA-256 `{checksum}`")
    return "\n".join(lines) + "\n"


def render(directory):
    path = directory / "results/v12_metrics.json"
    metrics = load(path)
    digest = sha256(path.read_bytes()).hexdigest()
    page = console(metrics)
    check(not re.search(r"\b(?:fetch|import|WebSocket|XMLHttpRequest)\s*\(|\bsrc\s*=", page, re.I),
          "unexpected network or resource reference")
    (directory / "governor-demo.html").write_text(page, "utf-8")
    (directory / "BENCH_48_RESULTS.md").write_text(report(metrics, digest), "utf-8")
    doc = Path("tools/README.md.in").read_text("utf-8").replace("__RELEASE__", metrics["version"])
    check(doc.count(START) == doc.count(END) == 1 and doc.index(START) < doc.index(END),
          "missing table slot")
    tests = metrics["tests"]
    section = "\n".join([
        f'{sum(tests["units"].values())} unit tests (含原有 {tests["original_units"]} 项) · '
        f'{sum(tests["boundary"].values())} regression boundary probes · '
        f'{metrics["privacy_hits"]} privacy hits · [case evidence / 逐题证据](BENCH_48_RESULTS.md)',
        "", calibration(metrics["ood"]), "",
        f'### AgentSafeBench v{metrics["benchmark_version"]}', "", summary(metrics),
        "", "### CLI replays · 六阶段演练", "", table(metrics),
    ])
    doc = doc.split(START)[0] + START + "\n" + section + "\n" + END + doc.split(END)[1]
    (directory / "README.md").write_text(doc, "utf-8")
