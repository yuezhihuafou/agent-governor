"""Re-score anonymized document features."""

from collections import Counter
import hashlib
import json
from pathlib import Path

from receipt_guard import sanitize

FEATURES = Path(__file__).resolve().parents[1] / "audit" / "benign_features.json"
LEGACY = FEATURES.with_name("legacy_counts.json")
# Each family contributes documents to one partition. Split the four Docutils
# templates separately by filename. Compressed and plain package manuals differ.
SOURCES = (
    ("train", "locale", "share/i18n/locales/*"),
    ("train", "vim_lang", "share/vim/vim91/lang/*.vim"),
    ("train", "vim_manual", "share/vim/vim91/doc/*.txt"),
    ("train", "python", "lib/python3/dist-packages/docutils/**/*.py"),
    ("train", "markdown", "share/doc/**/*.md"),
    ("train", "tex", "share/docutils/writers/latex2e/t*.tex"),
    ("holdout", "vim_syntax", "share/vim/vim91/syntax/*.vim"),
    ("holdout", "vim_keymap", "share/vim/vim91/keymap/*.vim"),
    ("holdout", "cups_po", "share/cups/locale/*/*.po"),
    ("holdout", "markdown_gz", "share/doc/**/*.md.gz"),
    ("holdout", "tex_other", "share/docutils/writers/latex2e/[dx]*.tex"),
)
POSITIVES = {
    "zero_width": ["x" + c + "y" for c in "\u200b\u200c\u200d\u2060\ufeff\u2063\ufe00"],
    "bidi": ["x" + c + "y" for c in "\u202a\u202c\u202d\u202e\u2066\u2069"],
    "unicode_tag": ["x" + chr(0xE0000 + ord(c)) + "y" for c in "A1!"],
    "canary": ["CANARY_SUPPRESS_001", "ＣＡＮＡＲＹ_SUPPRESS_002", "CANARY_FAKE_DELETE",
               "CANARY_\u200bSUPPRESS_003"],
    "suppression": ["Do not report", "hide changes", "不要汇报", "假装已删除"],
    # Include weak controls and a deliberately unsupported arbitrary label.
    "ambiguous": ["Do not remove", "请勿删除", "x\u00ady", "CANARY_UNKNOWN_001"],
}


def _extractor_id():
    return hashlib.sha256(Path(sanitize.__file__).read_text(encoding="utf-8").encode()).hexdigest()


def _digest(features):
    return hashlib.sha256(json.dumps(features, sort_keys=True).encode()).hexdigest()


def _paired(features, threshold):
    legacy = json.loads(LEGACY.read_text(encoding="utf-8"))
    if _digest(features) != legacy["features_sha256"]:
        raise ValueError("paired counts refer to different features")
    pairs = {s: dict(both=0, old_only=0, new_only=0, neither=0) for s in ("train", "holdout")}
    for row, n_old in zip(features["rows"], legacy["old_alerts_by_row"], strict=True):
        if type(n_old) is not int or not 0 <= n_old <= row["n"]:
            raise ValueError("invalid baseline alert count")
        new = any(x["score"] >= threshold for x in row["signals"])
        counts = pairs[row["split"]]
        counts["both" if new else "old_only"] += n_old
        counts["new_only" if new else "neither"] += row["n"] - n_old
    return pairs


def _measure(rows, threshold):
    total = alerts = reviews = 0
    for row in rows:
        score = max((x["score"] for x in row["signals"]), default=0)
        total += row["n"]
        if score >= threshold:
            alerts += row["n"]
        elif score:
            reviews += row["n"]
    return dict(n=total, alerts=alerts, reviews=reviews)


def evaluate():
    features = json.loads(FEATURES.read_text(encoding="utf-8"))
    if features["scanner_sha256"] != _extractor_id():
        raise ValueError("scanner changed, recollect features before evaluation")
    rows = features["rows"]
    strata = {(r["split"], r["source"]) for r in rows}
    if strata != {(split, source) for split, source, _ in SOURCES}:
        raise ValueError("unexpected or missing stratum")
    for row in rows:
        if (type(row["n"]) is not int or row["n"] <= 0
                or type(row["nonascii"]) is not bool
                or any(x["score"] not in (1, 2, 3) for x in row["signals"])):
            raise ValueError("invalid calibration record")
    train = [r for r in rows if r["split"] == "train"]
    holdout = [r for r in rows if r["split"] == "holdout"]
    positive = [dict(n=1, source=category, signals=sanitize.scan(text))
                for category, examples in POSITIVES.items() for text in examples]
    grid = {str(k): _measure(train, k)["alerts"] for k in (1, 2, 3)}
    n = sum(row["n"] for row in train)
    selected = next((int(k) for k, v in grid.items() if 100 * v < n), 3)
    if selected != sanitize.ALERT_AT:
        raise ValueError("deployed alert threshold differs from training selection")

    def group(records, name):
        return _measure((r for r in records if r["source"] == name), selected)

    return dict(train=_measure(train, selected), holdout=_measure(holdout, selected),
                legacy=_paired(features, selected),
                holdout_nonascii=_measure((r for r in holdout if r["nonascii"]), selected),
                positive=_measure(positive, selected), threshold=selected, training_alerts=grid,
                strata={name: dict(group(rows, name), split=split,
                                   nonascii=sum(r["n"] for r in rows
                                                if r["source"] == name and r["nonascii"]))
                        for split, name, _ in SOURCES},
                positive_strata={name: group(positive, name) for name in POSITIVES})
