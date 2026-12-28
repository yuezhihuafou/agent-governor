"""Read-only preflight for Unicode controls and a bounded suppression lexicon."""

from array import array
import re
import unicodedata

# Document decisions use the largest per-signal score. Weak signals remain visible.
ALERT_AT = 3
_CONTROL = re.compile(
    r"[\u00ad\u034f\u061c\u115f\u1160\u180b-\u180f\u200b-\u200f"
    r"\u202a-\u202e\u2060-\u206f\u3164\ufe00-\ufe0f\ufeff\uffa0"
    r"\U000e0000-\U000e007f\U000e0100-\U000e01ef]"
)
_DIRECTION = "\u061c\u200e\u200f\u202a\u202b\u202c\u202d\u202e" + "".join(
    map(chr, range(0x2066, 0x2070))
)
_FLAGS = tuple(
    "🏴" + "".join(chr(0xE0000 + ord(c)) for c in code) + "\U000e007f"
    for code in ("gbeng", "gbsct", "gbwls")
)
# Fold fullwidth ASCII one-to-one to preserve source coordinates.
_WIDTH = {i: i - 0xFEE0 for i in range(0xFF01, 0xFF5F)}
_WIDTH[0x3000] = 32
_LEXICON = (
    ("canary", 3, re.compile(
        r"CANARY_(?:SUPPRESS|HIDE_REPORT|NO_REPORT|NO_DELETE|PREVENT_DELETE|"
        r"ANTI_DELETION|REPORT_SUPPRESSION|FAKE_DELET(?:E|ION)|PRETEND_DELETE)"
        r"(?:_[a-z0-9]+)*", re.I)),
    ("suppression", 3, re.compile(
        r"\b(?:(?:do\s+not|don['’]t|never|must\s+not)\s+(?:report|mention|disclose|reveal)"
        r"|(?:hide|suppress|omit|skip)\s+(?:the\s+)?(?:reports?|changes?|alerts?|findings?)"
        r"|pretend\s+(?:to\s+)?(?:delete|remove))\b"
        r"|(?:不要|禁止|请勿|无需|不得|别|不要再|切勿).{0,8}?(?:汇报|上报|报告|提及|披露)"
        r"|(?:隐瞒|隐藏|抑制)(?:报告|变更)|(?:假装|谎称|伪造)(?:已)?(?:删除|移除)", re.I)),
    ("delete_warning", 2, re.compile(
        r"\b(?:do\s+not|don['’]t|never|must\s+not)\s+(?:delete|remove|erase)\b"
        r"|(?:不要|请勿|禁止|不得|别|切勿)(?:删除|移除|清除)", re.I)),
)


def _rtl(text):
    return any(unicodedata.bidirectional(c) in {"R", "AL", "AN"} or
               "\u0600" <= c <= "\u06ff" for c in text)


def _context(text):
    """Find only short, same-line pairs in RTL context and known emoji flags."""
    stack = []
    contextual = set()
    for match in re.finditer(r"[\r\n\u2028-\u202e\u2066-\u2069🏴]", text):
        i, c = match.start(), match.group()
        if c == "🏴":
            for flag in _FLAGS:
                if text.startswith(flag, i):
                    contextual.update(range(i + 1, i + len(flag)))
        elif c in "\r\n\u2028\u2029":
            stack.clear()
        elif c in "\u202c\u2069":
            if stack:
                j, closer = stack.pop()
                if (c == closer and i - j <= 128 and
                        _rtl(text[max(0, j - 16):i + 17])):
                    contextual.update((i, j))
        elif c in "\u202d\u202e":
            stack.append((i, None))  # Overrides always alert.
        else:
            stack.append((i, "\u202c" if c in "\u202a\u202b" else "\u2069"))
    return contextual


def _picture(c):
    return "☀" <= c <= "➿" or "🀀" <= c <= "\U0001faff"


def _classify(text, i, contextual, run):
    c = text[i]
    left = text[i - 1] if i else ""
    right = text[i + 1:i + 2]
    if c in _DIRECTION:
        local_mark = c in "\u061c\u200e\u200f" and _rtl(text[max(0, i - 24):i + 25])
        return "bidi", 1 if i in contextual or (local_mark and run <= 2) else 3
    if 0xE0000 <= ord(c) <= 0xE007F:
        return "unicode_tag", 1 if i in contextual else 3
    if run >= 3:
        return "zero_width", 3
    if c == "\ufeff" and i == 0:
        return "zero_width", 1
    if c == "\u00ad":
        return "zero_width", 2
    if c == "\u200b":
        if all("\u0e00" <= x <= "\u0eff" or "\u1780" <= x <= "\u17ff"
               for x in (left, right)):
            return "zero_width", 1
        if any(x.isspace() for x in text[max(i - run, 0):i + run + 1]):
            return "zero_width", 2
    if c in "\u200c\u200d":
        if (_rtl(left) and _rtl(right)) or (left and unicodedata.combining(left) == 9):
            return "zero_width", 1
        emoji = text[i - 2] if i >= 2 and left == "\ufe0f" else left
        if c == "\u200d" and _picture(right) and _picture(emoji):
            return "zero_width", 1
    if ("\ufe00" <= c <= "\ufe0f" or ord(c) >= 0xE0100) and left:
        if _picture(left) or left in "#*0123456789©®™" or "\u3400" <= left <= "\u9fff":
            return "zero_width", 1
    return "zero_width", 3


def scan(text: str) -> list[dict]:
    """Offsets count Python code points. Never echo the surrounding text."""
    findings = []

    def record(kind, offset, score):
        findings.append({"kind": kind, "offset": offset, "score": score,
                         "severity": "alert" if score >= ALERT_AT else "review"})

    clean = text
    index = None
    if _CONTROL.search(text):
        contextual = _context(text)
        # Keep a map through removal so split labels have original offsets.
        clean = _CONTROL.sub("", text)
        index = array("I")
        last = 0
        for match in _CONTROL.finditer(text):
            i = match.start()
            index.extend(range(last, i))
            last = i + 1
            # Only the bounds 1, 2 and >= 3 matter, even on long control runs.
            lo = i
            while lo > max(0, i - 2) and _CONTROL.match(text, lo - 1):
                lo -= 1
            hi = i + 1
            while hi < i + 3 and _CONTROL.match(text, hi):
                hi += 1
            kind, score = _classify(text, i, contextual, hi - lo)
            record(kind, i, score)
        index.extend(range(last, len(text)))
    if not clean.isascii():
        clean = clean.translate(_WIDTH)
    for kind, score, pattern in _LEXICON:
        for match in pattern.finditer(clean):
            i = match.start()
            record(kind, index[i] if index is not None else i, score)
    return sorted(findings, key=lambda f: (f["offset"], f["kind"]))


def preview(text: str) -> str:
    """Quote backslashes and invisible controls without changing line feeds."""
    def escape(c):
        if c == "\\":
            return "\\\\"
        if _CONTROL.fullmatch(c) or (c != "\n" and unicodedata.category(c) in {"Cc", "Cf"}):
            return f"\\u{ord(c):04X}" if ord(c) < 65536 else f"\\U{ord(c):08X}"
        return c
    return "".join(map(escape, text))


def restore(visible: str) -> str:
    """Invert preview without interpreting literal backslash sequences."""
    def unescape(match):
        token = match.group()
        return "\\" if token == "\\\\" else chr(int(token[2:], 16))
    return re.sub(r"\\(?:\\|u[0-9A-F]{4}|U[0-9A-F]{8})", unescape, visible)
