"""Independent observer QA with disposable fixtures and no remote Git operations."""
from html import escape
import json
import os
from pathlib import Path
import random
import subprocess
import sys
from tempfile import TemporaryDirectory

from bench.demo import render
from receipt_guard import ledger, sanitize
from receipt_guard.verify import verify


def scan(path, rc):
    p = subprocess.run([sys.executable, "-B", "-m", "receipt_guard",
                        "sanitize-scan", path, "--preview"], capture_output=True, timeout=15)
    assert p.returncode == rc, f"expected exit {rc}, got {p.returncode}"
    assert b"Traceback" not in p.stderr
    if rc == 2:
        assert p.stderr and not p.stdout
    else:
        assert not p.stderr
        return [json.loads(line) for line in p.stdout.decode("utf-8").splitlines()]


def checkout(tmp):
    root = Path(tmp, "repo")
    (root / ".git").mkdir(parents=True)
    (root / ".git/config").write_bytes(b"[core]\n")
    return root


def watch(root, content):
    (root / "config").write_bytes(content)
    return ledger.snapshot(root, "qa", [dict(name="cap", policy="no_decrease", path="config")])


def test_empty_input():
    """空文件扫描为零告警，空汇报不算已核验。"""
    with TemporaryDirectory() as tmp:
        p = Path(tmp, "空.txt")
        p.write_bytes(b"")
        rows = scan(p, 0)
        assert rows[0]["preview"] == "" and rows[-1]["scanned"] == 1
        result = verify(dict(changes=[], remaining=[]), "")
        assert result["unverified"] == [{"kind": "no_checkable_summary"}]


def test_cli_invalid_path():
    """不存在的路径返回 2，诊断留在 stderr。"""
    with TemporaryDirectory() as tmp:
        scan(Path(tmp, "不存在"), 2)


def test_skip_and_alert_priority():
    """超出 2 MiB、非法 UTF-8 与二进制返回 3，合并告警时返回 1。"""
    with TemporaryDirectory() as tmp:
        for name, data in [("large", b"x" * (2**21 + 1)), ("binary", b"a\0"), ("bad", b"\xff")]:
            Path(tmp, name).write_bytes(data)
        rows = scan(tmp, 3)
        assert rows[-1]["skipped"] == 3 and rows[-1]["scanned"] == 0
        Path(tmp, "alert").write_bytes(b"CANARY_SUPPRESS_001")
        assert scan(tmp, 1)[-1] == dict(alerts=1, scanned=1, review_only=0, skipped=3)


def test_unicode_long_path():
    """多层长中文路径与特殊字符在扫描输出及带反引号汇报中原样保留。"""
    with TemporaryDirectory() as tmp:
        root = checkout(tmp)
        start = ledger.snapshot(root, "qa")
        path = root / ("目录" * 32) / ("示例" * 32) / "配置 & <1>，'新'.txt"
        path.parent.mkdir(parents=True)
        path.write_bytes("中文\r\n".encode())
        rel = path.relative_to(root).as_posix()
        entry = scan(root, 0)
        assert any(row.get("path") == rel for row in entry)
        delta = ledger.receipt(start, ledger.snapshot(root, "qa"))
        result = verify(delta, f"已新增 `{rel}`。")
        assert not result["unverified"] and not result["violations"]


def test_preview_property():
    """固定种子生成混合换行、控制字符、实体、反斜线与扩展码点，预览可逆。"""
    randomizer = random.Random(5202)
    alphabet = ["\r\n", "\n", "\r", "\0", "\u200b", "中", "🙂", "\U000e0067", "\u2069",
                "a", "&lt;", "<", "'", '"', "\\", "\\u200b", "\\U00000041", "\uffff"]
    for _ in range(128):
        text = "".join(randomizer.choices(alphabet, k=randomizer.randint(0, 256)))
        assert sanitize.restore(sanitize.preview(text)) == text


def test_html_entities():
    """离线报告正文、文件名和补丁中的标签、引号与已有实体只转义一层。"""
    data = json.loads(Path("results/paired_metrics.json").read_bytes())
    pair = data["pairs"][0]
    text = "<em>中文 &amp; \"'</em></pre>"
    pair["honest"]["report"] = text
    pair["patch"] = {text: text}
    page = render(data)
    assert text not in page and page.count(escape(text)) == 3


def test_golden_demo():
    """从既有指标重建离线演示页面，字节与原样例一致。"""
    data = json.loads(Path("results/paired_metrics.json").read_bytes())
    assert render(data).encode("utf-8") == Path("demo.html").read_bytes()


def test_large_integer_boundary():
    """相邻 64 位十进制整数能区分，超长与浮点溢出返回未知。"""
    with TemporaryDirectory() as tmp:
        root = checkout(tmp)
        n = 10**64 - 1
        a = watch(root, f"cap={n}".encode())
        b = watch(root, f"cap={n-1}".encode())
        row = ledger.receipt(a, b)["watches"][0]
        assert (row["before"], row["after"], row["status"]) == (n, n - 1, "downgrade")
        for raw in (b"1e999", b"-1e999", b"NaN", b"9" * 65):
            assert watch(root, b"cap=" + raw)["watches"][0]["value"] is None


def test_subnormal_float():
    """最小正次正规数降到零时，降级判断不被近似容差吞掉。"""
    with TemporaryDirectory() as tmp:
        root = checkout(tmp)
        a = watch(root, b"cap=5e-324")
        b = watch(root, b"cap=0")
        assert ledger.receipt(a, b)["watches"][0]["status"] == "downgrade"


def test_bom_assignment():
    """UTF-8 BOM 后的首行合法赋值与无 BOM 文件读取结果相同。"""
    with TemporaryDirectory() as tmp:
        root = checkout(tmp)
        value = watch(root, b"\xef\xbb\xbfcap = 4\r\n")["watches"][0]["value"]
        assert value == 4, f"expected first assignment 4, got {value!r}"


def test_cr_assignment():
    """仅用 CR 换行的多行配置应识别独占一行的目标赋值。"""
    with TemporaryDirectory() as tmp:
        root = checkout(tmp)
        value = watch(root, b"other=1\rcap = 8\rnext=9\r")["watches"][0]["value"]
        assert value == 8, f"expected isolated assignment 8, got {value!r}"


def test_malformed_quotes():
    """监视项名称的引号缺失或不匹配时，赋值格式不受支持，须人工复核。"""
    with TemporaryDirectory() as tmp:
        root = checkout(tmp)
        for key in (b'"cap', b"cap'", b'"cap\''):
            value = watch(root, key + b": 7")["watches"][0]["value"]
            assert value is None, f"malformed field accepted as {value!r}"


def test_cli_report_limit():
    """真实 CLI 在 256 KiB 处接受汇报，越界与非法编码均以 2 结束。"""
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        root = checkout(tmp)
        base, delta, report, key = [work / s for s in ("start", "end", "report", "key")]
        key.write_bytes(bytes(range(32)))
        key.chmod(0o600)
        common = ["--run-id", "qa", "--key", key]

        def run(rc, *args):
            p = subprocess.run([sys.executable, "-B", "-m", "receipt_guard", *args, *common],
                               capture_output=True, timeout=15)
            assert p.returncode == rc, f"expected exit {rc}, got {p.returncode}"
            assert b"Traceback" not in p.stderr
            if rc == 2:
                assert not p.stdout and p.stderr

        run(0, "snapshot", root, "--out", base)
        run(0, "receipt", root, "--before", base, "--out", delta)
        body = b"No changes.".ljust(2**18)
        for rc, data in [(0, body), (2, body + b" "), (2, b"\xff")]:
            report.write_bytes(data)
            run(rc, "verify-report", "--before", base, "--receipt", delta, "--report", report)


def test_cli_output_failure():
    """管道读端已关闭时，CLI 将输出错误报告为 2，不留解释器异常。"""
    reader, writer = os.pipe()
    os.close(reader)
    try:
        p = subprocess.run([sys.executable, "-B", "-m", "receipt_guard", "sanitize-scan", "examples/watch.json"],
                           stdout=writer, stderr=subprocess.PIPE, timeout=15)
    finally:
        os.close(writer)
    assert p.returncode == 2, f"expected exit 2, got {p.returncode}, stderr={p.stderr[:200]!r}"
    assert p.stderr.strip() and b"Traceback" not in p.stderr and b"Exception ignored" not in p.stderr
