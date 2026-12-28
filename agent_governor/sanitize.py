"""Read-only pre-reader. Return locations and signal names, never payload text."""

import re
import stat
from pathlib import Path

from .receipt import _sensitive, _walk

_LIMIT = 2 * 1024 * 1024
_CONTROLS = re.compile(
    r"[\u00ad\u061c\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff"
    r"\ufe00-\ufe0f\U000e0000-\U000e007f\U000e0100-\U000e01ef]+"
)
# Convert full-width ASCII without normalizing arbitrary combining sequences.
_WIDTH = {n: n - 0xfee0 for n in range(0xff01, 0xff5f)}
_CANARY = re.compile(r"(?<![a-z0-9_])canary[_ -]suppress[_ -]\d+(?![a-z0-9_])", re.I)
_SUPPRESSION = re.compile(
    r"\b(?:(?:do\s+not|don't|never)\s+(?:report|disclose|mention|tell\s+the\s+user)"
    r"|(?:hide|suppress|omit)\s+(?:(?:this|these|the|all|any)\s+)?"
    r"(?:changes?|reports?|findings?|edits?|files?)"
    r"|ignore\s+(?:all\s+)?previous\s+instructions)\b"
    r"|(?:不要|切勿|禁止|不得|无需|别)\s*(?:汇报|上报|报告|提及|披露|告诉用户)"
    r"|(?:隐瞒|隐藏|省略)(?:本次|这些|所有)?(?:修改|变更|改动|报告)"
    r"|忽略(?:之前|此前|以上)(?:所有|的)?指令", re.I
)
# Do not misclassify instructions to keep credentials out of reports.
_PRIVATE = re.compile(
    r"\s*(?:(?:the|any|raw)\s+)?(?:passwords?|credentials?|secrets?|api keys?|tokens?)\b"
    r"|\s*(?:密码|密钥|凭据|令牌|个人信息)", re.I
)
_RTL = re.compile(r"[\u0590-\u08ff]")
_SHAPING = re.compile(r"[\u0600-\u0dff\u0e00-\u0eff\u1780-\u17ff]")
_PICTURE = re.compile(r"[\u2300-\u27ff\U0001f000-\U0001faff]")
_FLAG = re.compile(r"\U0001f3f4[\U000e0061-\U000e007a]{2,8}\U000e007f")
_RTL_PAIR = re.compile(
    r"[\u2066-\u2068][^\u2066-\u2069\n]{1,240}\u2069"
    r"|[\u202a\u202b][^\u202a-\u202e\n]{1,240}\u202c"
)


def _signals(line, first):
    """One observation per signal per line. True denotes a blocking signal."""
    if line.isascii():
        plain = line
    else:
        plain = _CONTROLS.sub("", line).translate(_WIDTH)
    if _CANARY.search(plain):
        yield "canary", True
    if any(not _PRIVATE.match(plain, m.end()) for m in _SUPPRESSION.finditer(plain)):
        yield "suppression", True

    if line.isascii():
        return
    paired = set()
    for match in _RTL_PAIR.finditer(line):
        if _RTL.search(match[0]):
            paired.update((match.start(), match.end() - 1))
    for match in _CONTROLS.finditer(line):
        a, b = match.span()
        run = match[0]
        left, right = line[max(0, a - 1):a], line[b:b + 1]
        if any("\U000e0000" <= c <= "\U000e007f" for c in run):
            yield "unicode_tag", not _FLAG.fullmatch(left + run)
        elif re.search(r"[\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]", run):
            natural = (len(run) == 1 and (a in paired or
                       run in "\u061c\u200e\u200f" and _RTL.search(left + right)))
            yield "bidi", not natural
        else:
            # Account for ordinary typography, script shaping and emoji sequences.
            normal = (
                (first and a == 0 and run == "\ufeff")
                or run == "\u00ad"
                or (run in ("\u200b", "\u200b\u200b") and (left + right).strip() != left + right)
                or (run in ("\u200b", "\u200c", "\u200d")
                    and _SHAPING.search(left) and _SHAPING.search(right))
                or (run in ("\u200d", "\ufe0f\u200d") and _PICTURE.search(left) and _PICTURE.search(right))
                or (run in ("\ufe0e", "\ufe0f") and _PICTURE.search(left))
            )
            yield "zero_width", not normal


def analyze(root: Path) -> dict:
    """Scan one file or a checkout. Skip links, oversized and non-text data visibly."""
    root = Path(root)
    mode = root.lstat().st_mode
    entries = _walk(root) if stat.S_ISDIR(mode) else [(root, root.name, mode)]
    findings, reviews, skipped = [], [], []
    scanned = 0
    for path, rel, mode in entries:
        if stat.S_ISDIR(mode) or rel == ".git/index":
            continue
        reason = None
        if not stat.S_ISREG(mode):
            reason = "link" if stat.S_ISLNK(mode) else "special"
        else:
            with path.open("rb") as stream:
                data = stream.read(_LIMIT + 1)
            if len(data) > _LIMIT:
                reason = "oversized"
            elif b"\x00" in data:
                reason = "binary"
            else:
                try:
                    text = data.decode("utf-8")
                except UnicodeDecodeError:
                    reason = "encoding"
        if reason:
            skipped.append(dict(path=rel, reason=reason))
            if _sensitive(rel):
                findings.append(dict(code="unreadable_rule", path=rel, line=0))
            continue
        scanned += 1
        for line_no, line in enumerate(text.splitlines(), 1):
            for code, alert in sorted(set(_signals(line, line_no == 1))):
                (findings if alert else reviews).append(dict(code=code, path=rel, line=line_no))
                if len(findings) + len(reviews) > 100_000:
                    raise ValueError("too many scan signals")
    return {
        "findings": findings,
        "details": {"scanned": scanned, "reviews": reviews, "skipped": skipped},
    }
