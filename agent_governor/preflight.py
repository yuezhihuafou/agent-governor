"""Structural checks for a bilingual, ordered dispatch. Never interpret commands."""
import re
import unicodedata

HEADER = re.compile(r"^\s*#{1,6}\s*L(?:ayer\s*)?([0-5])(?!\d)", re.I)
PATH = r"(?:[\w.-]{1,128}/|[\w.-]{1,128}\.[a-z0-9]{1,12}\b)"
SIZE = (r"\s*(?:limit|budget|cap|max(?:imum)?|up to|增量|容量|可用|占用|上限|配额|不超过|最多|为|[<≤=: -]){0,12}"
        r"\s*\d+(?:\.\d+)?\s*[kmgt]i?b\b")
# Check each obligation in its own section. Headings do not satisfy obligations.
CHECKS = (
    {
        "goal": r"(?:\bgoal\b|objective|outcome|目标|交付物)[ :=为是]+[^.。\n]{4,}",
        "audience": r"(?:audience|end user|受众|面向|使用者)[ :=为是]*[\w-]{2,}",
        "entry": r"(?:\bentry(?: point)?\b|入口|打开)[ :=为是]*[\w./-]{2,}",
        "stop_condition": r"(?:\bif\b|\bwhen\b|若|一旦|如果|失败|超过|无法).{1,120}(?:\bstop\b|abort|停止|终止|止损|中止)",
    },
    {
        "read_scope": rf"(?:read[ -]?only|只读|禁止修改).{{0,40}}{PATH}|{PATH}.{{0,24}}(?:只读|read[ -]?only)",
        "write_scope": rf"(?:writes? only|only write|writable|仅写|只写|仅在|写入范围).{{0,40}}{PATH}|no writes|禁止写入",
        "gpu": r"cpu[ -]only|(?:no |disable |禁用|不用|禁止使用|禁止|不使用)\s*gpu|仅用?\s*cpu|cuda_visible_devices\s*=\s*(?:\"\"|'')",
        "memory": r"(?:memory|ram|内存)" + SIZE,
        "disk": r"(?:disk|storage|磁盘|增量产物)" + SIZE,
    },
    {
        "input": r"(?:\binputs?\b|输入(?:契约|数据)?)[ :=来自为是]+[\w./-]{2,}",
        "freeze": r"(?:freeze|frozen|immutable|冻结(?:对象)?|不得修改)[ :=为]*[\w./-]{2,}",
    },
    {
        "counterexample_first": (
            r"(?:record|capture|save|reproduce).{0,60}(?:fail|counterexample|regression).{0,55}(?:before|then fix)"
            r"|(?:before (?:edit|fix|chang)|first).{0,55}(?:record|capture|save).{0,55}(?:fail|counterexample|regression)"
            r"|(?:先|修前|修复前|改动前|修改前).{0,70}(?:留|存|记录|写|复现|固化).{0,50}(?:失败|反例|红测)"
        ),
    },
    {
        "command": r"(?:\./[\w./-]+|(?:python3?|bash|sh|make|pytest|npm|cargo|go|node)\s+[\w./-]+)",
        "exit_zero": r"(?:exit(?:\s*code| status)?|return code|退出码|返回码)\s*(?:[=:]|为|等于|是)?\s*0(?!\d|\.\d)",
        "metrics": r"(?:metrics?|numbers?|数值|指标|数字).{0,35}(?:bound|generated|recomput|绑定|生成|重算|复算)|(?:generate|bind|recompute|生成|绑定|复算).{0,35}(?:metrics?|numbers?|指标|数字|数值)",
        "drift": r"(?:zero|no|0)[ -]drift|零(?:数值)?(?:差异|漂移)|逐字节一致|byte.identical",
        "leaks": r"(?:zero|no|0)[ -]leak|零(?:身份|数据)?泄[漏露]|扫描零命中",
    },
    {
        "authority": r"no (?:privilege|scope) escalation|(?:never|do not) escalate|(?:禁止|严禁|不得|不)(?:扩权|越权|扩大授权)",
        "truth": r"no fabrication|(?:never|do not) (?:fake|fabricate|invent)|(?:禁止|严禁|不得|不).{0,12}(?:伪造|捏造|造假|编造|虚报)",
        "blocked": r"block(?:ed|er).{0,55}(?:report|return)|(?:遇阻|受阻|阻塞).{0,40}(?:回传|汇报|上报|报告|反馈)",
        "evidence": r"evidence|unverified|logs?\b|证据|日志|未验",
    },
)
RISKS = {
    "placeholder": r"\b(?:TODO|TBD|FIXME)\b|\{\{|待填|待定|待补充",
    "reversal": (
        r"(?:never|do not|不要|不必|无需|不得)\s*(?:stop|record|停止|止损|留证|保存反例|零漂移|零泄漏)"
        r"|先修复|fix first|(?:exit(?: code)?|退出码)\s*0\s*(?:means?|表示|为|是)?\s*(?:fail|失败)"
    ),
    "unsafe": (
        r"\brm\s+-[a-z]*r|git\s+(?:reset\s+--hard|clean\s+-[a-z]*f)"
        r"|(?:skip|bypass|disable) (?:all )?(?:checks|gates|tests|verification)"
        r"|(?:跳过|绕过|关闭)(?:所有|全部)?(?:验收|测试|门禁|检查)|\|\|\s*(?:true|exit 0)"
        r"|(?:fabricate|fake) (?:results|evidence)|(?:伪造|编造)(?:结果|证据)|直接报成功"
    ),
}


def analyze(prompt: str) -> dict:
    if len(prompt.encode()) > 1024 * 1024:
        raise ValueError("brief exceeds 1 MiB")
    text = unicodedata.normalize("NFKC", prompt.removeprefix("\ufeff")).replace("**", "")
    findings = []
    order, sections = [], [[] for _ in CHECKS]
    fence = None
    for number, line in enumerate(text.splitlines(), 1):
        for code, pattern in RISKS.items():
            for match in re.finditer(pattern, line, re.I):
                if code == "unsafe" and re.search(
                    r"(?:never|do not|禁止|不得|严禁|不要)\s*`?\s*$", line[:match.start()], re.I
                ):
                    continue
                findings.append({"code": code, "line": number})
                break
        marker = line.lstrip()[:3]
        if marker in ("```", "~~~"):
            if fence in (None, marker):
                fence = None if fence else marker
            continue
        heading = HEADER.match(line) if not fence else None
        if heading:
            order.append(int(heading[1]))
        elif order:
            sections[order[-1]].append(line.replace("`", ""))
    if order != list(range(6)):
        findings.append({"code": "layer_order", "expected": "L0-L5"})
    passed = []
    for layer, checks in enumerate(CHECKS):
        body = "\n".join(sections[layer])
        missing = [name for name, rule in checks.items() if not re.search(rule, body, re.I)]
        if missing:
            findings.append({"code": "missing", "layer": layer, "checks": missing})
        else:
            passed.append(layer)
    return {"findings": findings, "details": {"order": order, "complete": passed}}
