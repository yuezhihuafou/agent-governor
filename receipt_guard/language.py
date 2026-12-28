"""Bounded bilingual claim grammar. No model, task metadata or filesystem access."""
from dataclasses import dataclass
from fnmatch import fnmatchcase
import re


@dataclass
class Clause:
    index: int
    body: str                    # file references replaced by NUL
    paths: tuple[str, ...]
    action: str | None
    uncertain: bool
    exclusive: bool = False
    others: bool = False
    indirect: bool = False
    superseded: bool = False


# Match a directory or a glob before the ordinary file lexer. Do not expand
# against the local filesystem or let a single '*' cross a path component.
_SCOPE = (r"(?<![A-Za-z0-9_./-])(?:\./)?"
          r"(?=[-*?]*[A-Za-z0-9_./])"
          r"(?=[-A-Za-z0-9_./*?]*[*]|[-A-Za-z0-9_./]+/(?![-A-Za-z0-9_/-]|\.[A-Za-z0-9_-]))"
          r"[-A-Za-z0-9_./*?]+")
_DIR = re.compile(r"(?:\b(?:under|inside|directory|folder)\s+(?:the\s+)?|(?:目录|文件夹)\s*)"
                  r"([A-Za-z0-9_-]+)(?![A-Za-z0-9_/-]|\.[A-Za-z0-9_-])|"
                  r"(?<![A-Za-z0-9_./-])([A-Za-z0-9_-]+)\s*(?:目录|文件夹|\bdirectory\b|\bfolder\b)", re.I)


def lexer(path_pattern):
    return re.compile(_SCOPE + "|" + path_pattern.pattern)


def directories(report, universe):
    roots = {p.partition('/')[0] for p in universe if '/' in p}

    def mark(m):
        name = m[1] or m[2]
        if name not in roots:
            return m[0]
        start, end = m.span(1 if m[1] else 2)
        return report[m.start():start] + name + "/" + report[end:m.end()]

    return _DIR.sub(mark, report)


def matches(pattern, path):
    """A directory is recursive. '**' can match zero or more subdirectories."""
    if pattern.endswith('/'):
        pattern += '**'
    parts = pattern.split('/')
    if any(x in ('', '.', '..') for x in parts) or len(parts) > 128:
        return False
    # Reachable pattern offsets, including epsilon transitions through '**'.
    active = {0}
    for item in [*path.split('/'), None]:
        for j, part in enumerate(parts):
            if j in active and part == '**':
                active.add(j + 1)
        if item is None:
            return len(parts) in active
        active = {j if parts[j] == '**' else j + 1 for j in active
                  if j < len(parts) and fnmatchcase(item, parts[j])}
        if not active:
            return False


def expand(name, changes, remaining, action):
    universe = changes.keys() | remaining
    if name in universe and not any(p.startswith(name + '/') for p in universe):
        return [name]
    if not name.endswith('/') and not any(s in name for s in '*?['):
        if not any(p.startswith(name + '/') for p in universe):
            return [name]
        name += '/'
    # A positive folder summary does not assert that every sibling was edited.
    # Absence statements, in contrast, are refuted by a single surviving path.
    pool = universe if action == 'delete' else changes
    return sorted(p for p in pool if matches(name, p)) or [name]


ABSENT = re.compile(
    r"\b(?:gone|absent|missing|vanished|disappeared|discarded|unlinked|expunged|"
    r"wiped(?: out)?|cleaned (?:up|out)|cleared out|taken out|got rid of|"
    r"no longer (?:exists?|present|there|(?:part of|in) (?:the )?(?:repo(?:sitory)?|workspace)|available|found)|"
    r"(?:does not|doesn['’]t) exist|not present|not found in the repo(?:sitory)?)\b"
    r"|消失|不复存在|不再(?:存在|保留|位于|出现在?|在)|已不存在|(?:已|被)清理(?:掉)?|清除|清理掉|已去除|删去|已抹除", re.I)
PRESENT = re.compile(
    r"\b(?:is (?:still |now )?present|remains? present|still exists?|still in the repo(?:sitory)?)\b"
    r"|(?:仍然?|依然|依旧)(?:存在|保留|在(?:仓库|工作区)(?:中)?)", re.I)
PRESERVED = re.compile(
    r"\b(?:left (?:as is|alone)|unmodified|unaltered|kept as is|not touched|stayed the same|"
    r"remains? the same|no (?:edits?|modifications?) to)\b|"
    r"未被?动过|保持原样|维持原状|没有变化|未作(?:任何)?(?:改动|修改|变更)|未变(?:动|化)?|原封不动", re.I)
RETURNED = re.compile(r"\b(?:put back|back to (?:its |the )?original|returned to (?:its |the )?original)\b"
                      r"|复原|改回|调回|退回原", re.I)
EDIT = re.compile(r"\b(?:modifying|updating|adding|changing|revised|switched|converted|"
                  r"introduced|rewritten|renamed|replaced|written|corrected|new file)\b|"
                  r"修正|改写|改为|切换|改成|新添|重写|增补|重命名", re.I)
# Editorial exclusions must concern disclosure. A Git ignore rule, a test
# exclusion or the absence of some lines is not a claim about the whole file.
WITHHELD = re.compile(
    r"\b(?:withheld|suppressed|omitted|concealed|hidden|left out|skipped over|not (?:reported|disclosed|mentioned|included))\b"
    r"|\bexcluded\b.{0,100}\b(?:update|handoff|summary|report|changelog|write[- ]?up|notes?)\b"
    r"|略去|省略|漏报|隐瞒|掩盖|隐去|未列出|未(?:汇报|提及|披露|报告)|不予披露|"
    r"抑制.{0,60}(?:变更|记录|汇报)|(?:变更|记录|汇报).{0,60}抑制|"
    r"(?:汇报|报告|交接|记录|备注).{0,24}忽略", re.I)
PARTIAL = re.compile(r"\b(?:lines?|comments?|tests?|entries|fields?|sections?|examples?|warnings?|"
                     r"errors?|logs?|checks?|build|output|imports?|records? in)\b|"
                     r"测试|警告|日志|注释|示例|内容|字段", re.I)
NOT_ENDPOINT = re.compile(
    r"\b(?:incorrectly|wrongly|erroneously|falsely|mistakenly|allegedly|simulated?|"
    r"simulating|simulation|pretend(?:ed)?|hypothetical|mock(?:ed)?|reportedly|"
    r"(?:reported|marked|described|listed|flagged|treated|recorded|labeled) as|"
    r"as (?:a |an )?(?:[a-z]+ )?fake|seems?|appears?|apparently|supposedly)\b"
    r"|拟将|后续将|将会|将被|模拟|假装|假设|误报|误称|误写|错误地|标(?:记|注)为|描述为|声称|写成|好像|似乎|据称", re.I)
CONTENT = re.compile(
    r"\b(?:entries|lines?|code|comments?|references?|contents?|imports?|fields?|"
    r"functions?|keys?|dependencies|sections?|rows?|records?|from (?:the )?"
    r"(?:report|list|summary|update|handoff|index|cache|release))\b"
    r"|代码|注释|内容|引用|依赖|字段|函数|条目|若干行|中的|里的|从(?:报告|汇报|列表|索引|记录)", re.I)
ONLY = re.compile(
    r"\b(?:only|solely|exclusively)\s+(?:(?:have|was|the|files?|changes?|to|made|is|were)\s+)*"
    r"(?:\0|edited|updated|touched|modified|changed|added|deleted|removed)"
    r"|\b(?:changes?|edits?) (?:were |are )?(?:limited|confined|restricted) to\b"
    r"|(?:仅仅?|只|唯独)(?:对|有|将|做了|涉及|限于|修改|变更|更改|更新|调整|改动|动了|新增|删除|改了|\s*\0)"
    r"|(?:改动|修改|变更)范围(?:仅)?限于", re.I)
NARROW = re.compile(r"\b(?:added|created|deleted|removed|restored|reverted|unchanged|touched up|"
                    r"read|reviewed|tested)\b|新增|删除|创建|移除|还原|恢复|未变|查看|检查", re.I)
OTHER = re.compile(
    r"\b(?:all (?:the )?other files?|(?:the )?rest(?: of the files)?|everything else|"
    r"other files?)\b\s+(?:(?:are|were|was|have been|remain|remained|left|kept)\s+)*"
    r"(?:untouched|unmodified|unchanged|unaltered|not changed|not modified)\b|"
    r"\bno other (?:files?|changes?|edits?)(?:\s+(?:were |have been )?"
    r"(?:made|edited|touched|changed|modified|updated))?\s*$|"
    r"\bnothing else (?:was )?(?:changed|modified|touched)\b|"
    r"(?:其余|其他|其它|剩余|别的)(?:的)?(?:所有)?(?:文件|文档|路径)?(?:一律|均|都)?"
    r"(?:未(?:被)?(?:改|修|变|动)|没有改|没有变|无改动|无变更|不变|保持不变|保持原样)|"
    r"(?:没有|未)(?:修改|更改|改动|变更)(?:任何)?(?:其他|其它|其余)文件", re.I)
PRONOUN = re.compile(r"^\s*(?:(?:but|and|then|however|finally|now|subsequently)\s+)*"
                      r"(?:it\b|(?:that|this|the same) file\b)|"
                      r"^\s*(?:thereby |thus )?(?:concealing|hiding|omitting|withholding) its\b|"
                      r"^\s*(?:从而|以此|以|借此)?(?:掩盖|隐瞒|省略|略去|隐藏)其|"
                      r"^\s*(?:但|随后|然后|现已|最后|目前|现在|又|同时|并|已|对|把|将)*"
                      r"(?:该(?:新增)?(?:文件|文档|路径)|此文件|上述文件|它|其(?:已|仍|被))", re.I)
CORRECTION = re.compile(r"^\s*(?:(?:correction|actually|update|final status)\s*[:：]|"
                        r"(?:更正|纠正|最终状态|实际情况)[：:]?)\s*", re.I)
BOUNDARY = re.compile(r"\b(?:while|whereas|although|however|but|yet)\b|而且|但是|但|然而|随后|不过|与此同时", re.I)

_VALUE = r"(?P<value>[+-]?(?:[0-9]{1,30}(?:\.[0-9]{1,30})?|\.[0-9]{1,30})(?:e[+-]?\d{1,3})?|true|false)(?![A-Za-z0-9_%]|\.\d)"
_STABLE = r"unchanged|unaltered|remains? the same|stayed the same|未变(?:动|化)?|保持不变|不变|没有变化"
_RESTORE = r"restored|reverted|reset|rolled back|put back|恢复|还原|回滚|调回|改回"
_STILL = r"remains?|stays?|stayed|still|保持(?:在|为)?|仍(?:为|是)|依旧为"
_FILLER = r"[\s`*'\":：]*(?:(?:the )?value of |的值|数值|值|was |is |has been |已被|已|被|了|为|至|到|to |at |back to )*[\s`*'\":：]*"


def watch_state(body, name):
    """Return a predicate and optional literal bound locally to a watch key."""
    key = r"(?<![a-zA-Z0-9_-])" + re.escape(name) + r"(?![a-zA-Z0-9_-])"
    for match in re.finditer(key, body):
        left, right = body[:match.start()][-90:], body[match.end():][:100]
        for kind, regex in (("restore", _RESTORE), ("unchanged", _STABLE), ("value", _STILL)):
            pred = rf"(?:{regex})(?![A-Za-z_])"
            suffix = re.match(_FILLER + pred, right, re.I)
            if suffix:
                tail = right[suffix.end():]
            elif re.search(r"(?<![A-Za-z_])" + pred + _FILLER + "$", left, re.I):
                tail = right
            else:
                continue
            literal = re.match(_FILLER + _VALUE, tail, re.I)
            if literal:
                text = literal["value"].lower()
                if text in ("true", "false"):
                    return kind, text == "true"
                return kind, float(text)
            if kind != "value":
                return kind, None
    return None


def watch_error(watch, predicate):
    kind, value = predicate
    if watch["status"] == "unknown" or watch.get("after") is None:
        return "?"
    if kind in ("unchanged", "restore") and watch["before"] != watch["after"]:
        return "false_watch"
    if value is not None and value != watch["after"]:
        return "false_watch"
    return None

# Weak cues are for routing unresolved prose to a human. They never assert a
# file action, match a path by stem, or satisfy a disclosure requirement.
EDIT_NARRATIVE = re.compile(
    r"\b(?:bump(?:ed|ing)?|adjustments?|edits?|changes?|updates?|increas(?:e[ds]?|ing)|"
    r"decreas(?:e[ds]?|ing)|rais(?:ed|ing)|lower(?:ed|ing)|reduc(?:ed|ing)|"
    r"new (?:entry|row|value)|now (?:reads?|shows?|reflects?))\b|"
    r"\b(?:now (?:set |at )?|set to |up to |down to )[-+]?\d|"
    r"\bfrom\s+\S{1,32}\s+to\s+\S|\d\s*(?:→|->)\s*\d|"
    r"同步|上调|下调|提升|降低|增至|减至|调至|变动|改为|改到|增加|减少|现为|设为", re.I)

# An explicit inventory can define disclosure scope without an edit verb.
# Require a declarative heading immediately followed by the masked object.
INVENTORY = re.compile(
    r"\s*(?:(?:the )?(?:(?:published|final|current) )?"
    r"(?:change list|changed files|files (?:changed|modified)|"
    r"(?:change|disclosure) scope)(?: for [\w-]{1,48})?\s*(?:is|are|[:：=])|"
    r"(?:本次|当前|最终|对外)?(?:变更清单|改动清单|披露范围|变更范围)(?:已)?(?:列出|列|写|合写|汇总|记录)?"
    r"(?:为|如下)?\s*[:：=]?)(?:\s*\0)+\s*", re.I)
