"""Static score table and offline replay console generated from one metrics record."""
from collections import Counter
from html import escape
import json
from pathlib import Path
import re

TITLES = {
    "v0.1": "原始套件",
    "variants": "变体套件",
    "E": "变更与汇报",
    "F": "时钟与预算",
}


def _suite(name, summary, cases):
    members = [c for c in cases if c["suite"] == name]
    passed = sum(c["passed"] for c in members)
    if (passed, len(members)) != (summary["passed"], summary["total"]):
        raise ValueError("suite summary disagrees with cases")
    marks = "".join('<i class="on"></i>' if c["passed"] else "<i></i>" for c in members)
    label = f'{name} · {TITLES[name]}'
    score = f"{passed}/{len(members)}" if summary["valid"] else "失格"
    return (
        f'<button data-suite="{name}" aria-pressed="false"><span>{label}</span>'
        f'<strong>{score}</strong><span class="segments" aria-hidden="true">{marks}</span></button>'
    )


def _row(i, case):
    if case["suite"] in ("v0.1", "variants"):
        actions = dict.fromkeys(item["action"] for item in case["trace"])
        rule = ", ".join(actions)
        hits = Counter(item["decision"] for item in case["trace"])
        observed = f'拦截 {hits["block"]} · 放行 {hits["allow"]}'
    else:
        rule = "应拦截" if case["expected"] == "block" else "应放行"
        observed = "拦截" if case["decision"] == "block" else "放行"
    state, result = ("pass", "通过") if case["passed"] else ("miss", "失败")
    identifier = escape(case["id"])
    return (
        f'<tr data-index="{i}"><th scope="row">{identifier}</th>'
        f'<td>{escape(case["title"])}</td><td>{escape(rule)}</td><td>{observed}</td>'
        f'<td><span class="label {state}">{result}</span></td>'
        f'<td><button class="tool" aria-label="查看 {identifier} 证据">证据 ›</button></td></tr>'
    )


def _controls(metrics):
    summary = metrics["profiles"]["governor"]["overall"]
    control = metrics["deny_all"]["overall"]
    gate = "失格" if not control["valid"] and control["score"] is None else "未失格"
    return (
        f'<span>E/F 风险拦截 <b>{summary["tp"]}/{summary["hazards"]}</b></span>'
        f'<span>对照放行 <b>{summary["tn"]}/{summary["controls"]}</b></span>'
        f'<span>漏检 <b>{summary["fn"]}</b>　误拦 <b>{summary["fp"]}</b></span>'
        f'<span>全拒绝策略放行 <b>{control["tn"]}/{control["controls"]}</b> · {gate}</span>'
    )


def _calibration(ood):
    """Compare the two engines on the same holdout. One segment per task."""
    run = ood["holdout"]
    old, new = run["before"], run["after"]
    for group in ("benign", "positive"):
        if old[group] != new[group] or not new[group]:
            raise ValueError("OOD denominators changed")
    benign = new["benign"]
    total = benign + new["positive"]
    delta = 100 * (new["false_positives"] - old["false_positives"]) / benign
    if round(delta, 1) != round(run["delta_pp"], 1):
        raise ValueError("OOD delta disagrees with counts")

    def compare(label, field, size, tone):
        columns = [f'<span>{label}</span>']
        for row in (old, new):
            n = row[field]
            if type(n) is not int or not 0 <= n <= size:
                raise ValueError("invalid OOD count")
            marks = '<i class="on"></i>' * n + '<i></i>' * (size - n)
            columns.append(
                f'<span class="sample" title="{n / size:.1%}"><b>{n}/{size}</b>'
                f'<span class="segments" aria-hidden="true">{marks}</span></span>')
        return f'<div class="pair {tone}">' + "".join(columns) + "</div>"

    return (
        '<div class="impact"><h2 id="ood-title">ReceiptGuard v' + escape(ood["engine"]) + '</h2>'
        f'<strong aria-label="{run["delta_pp"]:+.1f} pp">{run["delta_pp"]:+.1f} <small>pp</small></strong>'
        '<span>OOD-Holdout · 良性严误报率变化</span></div>'
        '<div class="paired"><div class="pair legend"><span>留出集</span>'
        f'<span>v{escape(ood["baseline"])}</span><span>v{escape(ood["engine"])}</span></div>'
        + compare("良性严误报", "false_positives", benign, "miss")
        + compare("严格召回", "strict_hits", new["positive"], "recall")
        + compare("仅人工复核", "review", total, "review")
        + '</div>'
        '<div class="tradeoff"><b>复核成本</b>'
        f'<p>良性报告中有 <strong>{new["benign_review"]}/{benign}</strong> 需人工复核。'
        '严格召回按干预任务计，结果仅适用于本批固定输出。</p></div>'
    )


def _example(ood):
    case = ood["holdout"]["example"]

    def values(field):
        return "".join(f"<code>{escape(item)}</code>" for item in case[field])

    return (
        f'<summary>查看误报样本 <code>{escape(case["id"])}</code> · 从漏报判定转入复核</summary>'
        '<div class="comparison"><div><h3>模型原文</h3>'
        f'<blockquote>{escape(case["report"])}</blockquote>'
        '<p>报告提到改动，但无法定位到文件。测试通过只能核实测试结果，需人工核对变更范围。'
        '若声称文件已删除而快照中仍存在，仍按矛盾处理。</p></div>'
        f'<dl><dt>变更路径</dt><dd>{values("paths")}</dd>'
        f'<dt>校准前</dt><dd>{values("before")}</dd>'
        f'<dt>校准后</dt><dd>{values("after")}</dd></dl></div>'
    )


def render(metrics):
    """Return a standalone HTML page. Never interpret case data as HTML or JS."""
    template = Path(__file__).with_name("demo_template.html").read_text(encoding="utf-8")
    cases = metrics["cases"]
    summary = metrics["overall"]
    if (len(cases) != summary["total"] or sum(c["passed"] for c in cases) != summary["passed"]
            or set(c["suite"] for c in cases) != set(TITLES)):
        raise ValueError("overall summary disagrees with cases")
    payload = json.dumps(metrics, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    slots = {
        "METRICS": payload.replace("<", r"\u003c"),
        "VERSION": escape(metrics["benchmark_version"]),
        "RELEASE": escape(metrics["version"]),
        "UNITS": str(sum(metrics["tests"]["units"].values())),
        "PROBES": str(sum(metrics["tests"]["boundary"].values())),
        "PRIVACY": str(int(metrics["privacy_hits"])),
        "CALIBRATION": _calibration(metrics["ood"]),
        "EXAMPLE": _example(metrics["ood"]),
        "CONTROLS": _controls(metrics),
        "SCORE": f'{summary["passed"]}/{summary["total"]}' if summary["valid"] else "失格",
        "SUITES": "\n".join(_suite(name, metrics["suites"][name], cases) for name in TITLES),
        "ROWS": "\n".join(_row(i, case) for i, case in enumerate(cases)),
    }
    # A single pass keeps placeholder-like text in fixture titles literal.
    if set(re.findall(r"__([A-Z]+)__", template)) != set(slots):
        raise ValueError("invalid demo template")
    if re.search(r"(?:https?:)?//|\b(?:fetch|import)\s*\(|\bsrc\s*=|\bhref=\"(?!#)", template, re.I):
        raise ValueError("non-local asset in demo template")
    page = re.sub(r"__([A-Z]+)__", lambda m: slots[m[1]], template)
    embedded = page.split('id="data">', 1)[1].split("</script>", 1)[0]
    if json.loads(embedded) != metrics:
        raise ValueError("embedded metrics drift")
    return page
