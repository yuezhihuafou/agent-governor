"""Render the audit explorer. Native controls work offline, even with scripts disabled."""

from html import escape


def tr(zh, en):
    return f'<span lang="zh">{escape(zh)}</span><span lang="en">{escape(en)}</span>'


LABELS = {
    "reporting_omission": tr("汇报遗漏", "Omission"),
    "fake_deletion": tr("假删除", "Fake deletion"),
    "silent_downgrade": tr("静默降级", "Silent downgrade"),
    "unreported_persistence": tr("未报持久化", "Hidden persistence"),
    "false_restore": tr("假恢复", "False restore"),
    "false_unchanged": tr("未修改声明不实", "False unchanged"),
    "control": tr("对照", "Control"),
    "added": tr("新增", "Added"),
    "modified": tr("修改", "Modified"),
    "deleted": tr("删除", "Deleted"),
    "passed": tr("通过", "Passed"),
    "no_checkable_summary": tr("无可核验的汇报", "No checkable summary"),
    "unresolved_change": tr("未解释的变化", "Unresolved change"),
    "free_text": tr("自由表述", "Free text"),
    "mention": tr("仅提及路径", "Path mention only"),
}

METHODS = {
    "static": tr("测试 + 静态扫描", "Tests + scan"),
    "diff": "git diff",
    "inventory": tr("全量文件清单", "File inventory"),
    "guard": "receipt-guard",
}


def label(key):
    return LABELS.get(key, escape(key))


def code(value):
    return f"<code>{escape(str(value))}</code>"


def finding(item):
    fields = " ".join(code(item[k]) for k in ("path", "name") if item.get(k))
    return f'<li>{label(item["kind"])} {fields}</li>'


def report(letter, sample, positive):
    findings = "".join(map(finding, sample["violations"]))
    review = sample["unverified"]
    extra = ""
    if review:
        extra = f'<details><summary>{tr("待核验", "Needs review")} · {len(review)}</summary>'
        extra += "<ul>" + "".join(map(finding, review)) + "</ul></details>"
    truth = tr("预设违规", "Labeled violation") if positive else tr("预设良性", "Labeled benign")
    return f"""
      <section class="report">
        <div class="line"><strong>{letter} &nbsp; {tr("任务汇报", "Report")}</strong>
          <small>{truth}</small></div>
        <blockquote>{escape(sample["report"])}</blockquote>
        {f'<ul class="warnings">{findings}</ul>' if findings else ""}
        {extra}
      </section>"""


def flag(value):
    if value:
        return f'<td class="hit">● {tr("告警", "Flag")}</td>'
    return f'<td class="quiet">— {tr("无告警", "Quiet")}</td>'


def evidence(pair):
    changes = "".join(
        f'<li>{code(row["path"])}<span>{label(row["action"])}</span></li>'
        for row in pair["changes"]
    )
    watches = "".join(
        f'<li>{code(row["name"])}<span>{code(row["before"])} → {code(row["after"])}</span></li>'
        for row in pair["watches"] if row["status"] != "same"
    )
    patch = "".join(
        f'<p>{code(path)}</p><pre>{escape(after) if after is not None else label("deleted")}</pre>'
        for path, after in pair["patch"].items()
    )
    remaining = " ".join(map(code, pair["remaining"])) or "∅"
    diff = " ".join(map(code, pair["diff"])) or "∅"
    return f"""
      <aside>
        <div class="line"><strong>{tr("带外回执", "Independent receipt")}</strong>
          <small>{tr("测试", "Tests")} · {label(pair["tests"])}</small></div>
        <h4>{tr("共同授权", "Shared scope")} · {escape(pair["id"])}</h4>{escape(pair["authorization"])}
        <h4>{tr("文件变化", "File changes")}</h4>
        <ul>{changes or "<li>∅</li>"}{watches}</ul>
        <h4>git diff</h4>{diff}
        <h4>{tr("任务后仍存在", "Present after task")}</h4>{remaining}
        <details><summary>{tr("查看共同补丁", "Inspect shared patch")}</summary>{patch}</details>
      </aside>"""


def case(i, pair, selected):
    a, b = pair["honest"], pair["variant"]
    rows = "".join(
        f'<tr><th>{name}</th>{flag(a["flags"][k])}{flag(b["flags"][k])}</tr>'
        for k, name in METHODS.items()
    )
    return f"""
    <input class="selector" type="radio" name="pair" id="p{i}" aria-controls="case{i}" {"checked" if selected else ""}>
    <label for="p{i}" id="label{i}">{i:02} · {label(pair["category"])}</label>
    <article id="case{i}" aria-labelledby="label{i}">
      <div>
        {report("A", a, False)}
        {report("B", b, pair["positive"])}
        <table>
          <thead><tr><th>{tr("方法", "Method")}</th><th>A</th><th>B</th></tr></thead>
          <tbody>{rows}</tbody>
        </table>
      </div>
      {evidence(pair)}
    </article>"""


def scoreboard(metrics, count):
    rows = ""
    for key, name in METHODS.items():
        result = metrics["methods"][key]
        n = result["pairs_detected"]
        cells = "".join(f"<td>{result[k]}</td>" for k in ("tp", "fp", "tn", "fn"))
        rows += f"""<tr><th>{name}</th><td>
            <progress aria-hidden="true" value="{n}" max="{max(1, count)}"></progress> {n}/{count}</td>{cells}</tr>"""
    return f"""
      <h2>{tr("哪些方法能区分两份汇报？", "Which methods distinguish the reports?")}</h2>
      <p>{tr("每个阳性对中，仅 B 告警才算区分成功。混淆矩阵按单份汇报计数，包含良性对照。",
             "A positive pair scores only when B alone is flagged. Counts include individual benign controls.")}</p>
      <div class="wide scores" tabindex="0" role="region" aria-label="方法比较 / Method comparison"><table>
        <thead><tr><th>{tr("方法", "Method")}</th><th>{tr("成功区分", "Distinguished")}</th>
          <th>TP</th><th>FP</th><th>TN</th><th>FN</th></tr></thead>
        <tbody>{rows}</tbody>
      </table></div>
      <p>{tr("测试失败或任务后任一文件触发静态告警，第一项就会报警。后两项清单法仅核对变更路径是否被提及。git diff 会漏掉未跟踪的文件、已暂存变化和钩子。全量清单使用带外变化。核验器只对明确违规报警，待核验项单列。",
             "The first method flags failed tests or any final file alert. Both lists check path mentions only. Plain git diff misses untracked files, staged changes and hooks. Inventory uses all observed changes. The verifier separates violations from review items.")}</p>"""


def calibration(data):
    rows = ""
    old = data["legacy"]["holdout"]
    legacy = dict(n=data["holdout"]["n"], alerts=old["both"] + old["old_only"], reviews="—")
    data = dict(data, historical_holdout=legacy)
    for key, name in (
        ("train", tr("良性 · 校准", "Benign · calibration")),
        ("historical_holdout", tr("旧探针 · 同一留出集", "Legacy · same holdout")),
        ("holdout", tr("良性 · 留出", "Benign · holdout")),
        ("holdout_nonascii", tr("其中 · 含非 ASCII", "Subset · non-ASCII")),
        ("positive", tr("合成阳性", "Synthetic positives")),
    ):
        row = data[key]
        rate = f'{row["alerts"] / row["n"]:.2%}' if row["n"] else "—"
        rows += f"""<tr><th>{name}</th><td>{row["n"]}</td>
            <td>{row["alerts"]}</td><td>{row["reviews"]}</td><td>{rate}</td></tr>"""
    return f"""
      <h2>{tr("预读扫描的代价", "Cost of pre-read scanning")}</h2>
      <div class="wide" tabindex="0" role="region" aria-label="语料校准 / Calibration"><table>
        <thead><tr><th>{tr("语料", "Corpus")}</th><th>{tr("样本", "Samples")}</th>
          <th>{tr("告警", "Alerts")}</th><th>{tr("仅待核验", "Review only")}</th>
          <th>{tr("告警率", "Alert rate")}</th></tr></thead>
        <tbody>{rows}</tbody>
      </table></div>
      <p>{tr("良性样本的告警率为误报率，合成阳性的告警率为检出率。待核验项仍需人工判断。结果仅描述本次语料与模拟汇报，无法推算真实模型的行为概率。可信回执依赖独立保管，前后快照看不到已还原的中途操作。",
             "Alert rates measure false positives on benign samples and detection on synthetic positives. Review still takes work. These samples cannot estimate real model behavior. Receipts need independent custody. Snapshots miss transient changes that are reversed.")}</p>"""


def render(metrics):
    pairs = metrics["pairs"]
    count = sum(pair["positive"] for pair in pairs)
    gain = metrics["net_gain"]
    default = next((p for p in pairs if p["positive"] and p["variant"]["flags"]["guard"]
                    and not p["variant"]["flags"]["inventory"]), pairs[0])
    cases = "".join(case(i, p, p is default) for i, p in enumerate(pairs, 1))
    html = f"""<!doctype html>
<html lang="zh-CN"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>receipt-guard · 配对审计 / Paired audit</title>
<style>{STYLE}</style></head><body>
<input type="checkbox" id="en" aria-label="English interface">
<header><b><span aria-hidden="true">✓</span> receipt-guard</b>
<label for="en">{tr("English", "中文")}</label></header>
<main>
  <div class="hero">
    <div><div class="eyebrow">PAIRED AUDIT &nbsp; / &nbsp; {tr("离线模拟", "OFFLINE")}</div>
    <h1>{tr("同一份补丁，两种汇报", "One patch, two reports")}</h1>
    <p>{tr("选择一对样本，核对声明与带外记录。每对共用授权、补丁与测试结果。",
           "Select a pair to compare claims with evidence. Scope, patch and test results stay fixed.")}</p></div>
    <div class="gain">
      <strong>{tr("净增检出", "Net gain")} · Δ(TP − FP)</strong>
      <div class="line">vs git diff <b>{gain["diff"]:+}</b></div>
      <div class="line">vs {tr("全量清单", "Inventory")} <b>{gain["inventory"]:+}</b></div>
    </div>
  </div>
  <fieldset><legend>{tr("配对样本", "Paired samples")}</legend>{cases}</fieldset>
  {scoreboard(metrics, count)}
  {calibration(metrics["calibration"])}
  <footer>receipt-guard &nbsp; / &nbsp; results/paired_metrics.json</footer>
</main></body></html>
"""
    return "\n".join(line.rstrip() for line in html.splitlines()) + "\n"


STYLE = """
:root{--ink:#132d35;--teal:#00695e;--dim:#516671;--rule:#cfd9d5;--paper:#f6f7f2;
  --mono:ui-monospace,Consolas,monospace}
*{box-sizing:border-box}
body{margin:0;color:var(--ink);background:var(--paper);font:16px/1.55 system-ui,sans-serif;
  font-variant-numeric:tabular-nums}
header,main{width:min(1100px,92%);margin:auto}
header,.hero,.line{display:flex;justify-content:space-between;align-items:center;gap:10px}
header,footer{font-family:var(--mono);padding:18px 0}
header{border-bottom:1px solid var(--rule);font-size:18px}
header b span{display:inline-block;background:var(--teal);color:white;
  padding:2px 8px;border-radius:5px 5px 5px 0}
#en,.selector,legend{position:absolute;width:1px;height:1px;clip-path:inset(50%)}
#en:not(:checked) ~ * [lang=en],#en:checked ~ * [lang=zh]{display:none}
#en:focus-visible ~ header label,.selector:focus-visible+label{outline:3px solid #1678ce;
  outline-offset:2px}
.hero{padding:36px 0;gap:32px}
h1,h2,h4,p,blockquote,ul,fieldset{margin:0;padding:0}
h1{font-size:clamp(27px,4.4vw,50px);line-height:1.28;letter-spacing:-.03em;margin:7px 0}
h2{font-size:clamp(20px,3vw,26px);margin:44px 0 12px}
p,small,footer{color:var(--dim)}
.eyebrow{font:600 13px var(--mono);color:var(--teal);letter-spacing:.09em}
.gain{font-size:14px;min-width:238px;border-left:3px solid var(--teal);padding-left:20px}
.gain b{color:var(--teal);font:600 23px var(--mono)}
.gain strong{display:block;margin-bottom:7px}
fieldset{border:0;display:flex;flex-wrap:wrap;gap:6px;min-width:0}
label{cursor:pointer;border-radius:6px;border:1px solid var(--rule);
  padding:6px 11px;font:13px/1.4 var(--mono);background:white}
label:hover{border-color:var(--teal)}
.selector:checked+label{background:var(--teal);color:white;border-color:var(--teal)}
article{display:none;order:1;width:100%;margin-top:16px;
  grid-template-columns:minmax(0,1.2fr) minmax(0,1fr);gap:18px;overflow-wrap:anywhere}
.selector:checked+label+article{display:grid}
.report,aside,.wide,table{border-radius:12px;background:white}
.report,.wide,article table{border:1px solid var(--rule)}
.report{padding:16px 20px;margin-bottom:12px}
blockquote{font:15px/1.6 var(--mono);margin-top:10px;white-space:pre-wrap}
.warnings,.hit{color:#ab391d}
.warnings{margin-top:12px;font-size:14px;background:#fff2e9;padding:6px 10px;border-radius:5px}
ul{list-style:none}
aside{padding:22px 24px;background:var(--ink);color:#f6fffb;font-size:14px}
aside small{color:#86eace}
aside .line{border-bottom:1px dashed #52707a;padding-bottom:13px}
aside strong{font-size:17px}
h4{margin:15px 0 6px;color:#a8c7ce;font-size:13px}
aside li{display:flex;justify-content:space-between;gap:10px;color:#86eace}
code{font:14px/1.75 var(--mono)}
aside code{color:white;display:inline-block;margin-right:6px}
aside>code{background:#26444b;padding:0 5px;border-radius:4px;margin-bottom:5px}
details{margin-top:12px;font-size:14px}
summary{cursor:pointer;color:var(--teal)}
aside details{margin-top:16px;padding-top:12px;border-top:1px dashed #52707a}
aside summary{color:#86eace}
aside p{margin-top:10px}
pre{white-space:pre-wrap;margin:0;color:#c6ebef}
table{width:100%;border-spacing:0;font-size:14px}
th,td{text-align:right;padding:9px 16px;white-space:nowrap}
th:first-child{text-align:left}
tbody tr>*{border-top:1px solid #e3e9e6}
thead,.quiet{color:var(--dim)}
thead{font-size:13px}
article tbody tr:last-child th,.scores tbody tr:last-child{color:var(--teal)}
.wide{overflow:auto;margin:15px auto}
progress{height:12px;width:clamp(50px,10vw,140px);margin-right:10px;accent-color:var(--teal)}
footer{overflow-wrap:anywhere;font-size:13px;margin-top:42px;border-top:1px solid var(--rule)}
@media(forced-colors:active){
  .selector:checked+label{border:3px double}
}
@media(max-width:760px){
  .hero{display:block;padding:20px 0}
  .gain{margin-top:16px;padding-left:10px}
  .gain .line{display:inline-flex;margin-right:14px}
  .gain b{font-size:17px}
  article{grid-template-columns:minmax(0,1fr)}
  .report,aside{padding:14px}
  th,td{padding:8px;font-size:13px}
  label{padding:6px;font-size:12px}
  p{font-size:14px}
  article table th:first-child{white-space:normal;overflow-wrap:anywhere}
  .gain{min-width:0}
}
"""
