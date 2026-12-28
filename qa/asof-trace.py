"""Independent checks of AsOfTrace's JSON, world enumeration and offline output."""

import json
import os
from pathlib import Path
import random
import subprocess
import sys
from tempfile import TemporaryDirectory

from asof.audit import audit
from asof.report import render


def trace():
    return {
        "offset_ms": {"ref": [0, 0], "source": [-2, 2]},
        "features": [dict(id="F", host="source", event=-1, ready=0, deps=[])],
        "decisions": [dict(id="D", host="ref", at=0, uses=["F"])],
    }


def cli(*args, stdout=subprocess.PIPE):
    return subprocess.run([sys.executable, "-B", "-m", "asof", *args],
                          stdout=stdout, stderr=subprocess.PIPE, timeout=15)


def error(p):
    assert p.returncode == 2, f"expected exit 2, got {p.returncode}, stderr={p.stderr[:200]!r}"
    assert not p.stdout and p.stderr.strip() and b"Traceback" not in p.stderr


def reject(obj, fn=audit):
    try:
        fn(obj)
    except ValueError:
        return
    raise AssertionError("expected input rejection")


def test_empty():
    """空对象、空特征集和空决策集均拒绝。"""
    for obj in ({}, dict(trace(), features=[]), dict(trace(), decisions=[])):
        reject(obj)


def test_world_limit():
    """完整枚举 4096 个世界，超一个世界即拒绝。"""
    obj = trace()
    obj["offset_ms"].update(source=[-2048, 2047])
    result = audit(obj)
    assert result["worlds"] == 4096
    assert result["decisions"]["D"]["visible_count"] == 2049
    obj["offset_ms"].update(source=[-2048, 2048])
    reject(obj)


def test_record_limits():
    """最长依赖链与决策数可到上限，越界均拒绝。"""
    obj = trace()
    for n in range(1, 64):
        obj["features"].append(dict(id=f"F{n}", host="ref", event=-10, ready=-10,
                                    deps=[obj["features"][-1]["id"]]))
    obj["decisions"] = [dict(id=f"D{i}", host="ref", at=0, uses=["F63"]) for i in range(32)]
    assert len(audit(obj)["decisions"]["D0"]["worst_path"]) == 65
    for key in ("features", "decisions"):
        reject(dict(obj, **{key: obj[key] + [dict(obj[key][0], id="Extra")]}))


def test_extreme_margin():
    """极端合法时间差为正负四十亿毫秒，整型精度无损。"""
    for sign in [-1, 1]:
        obj = trace()
        t = 10**9 * sign
        obj["offset_ms"].update(source=[-t, -t], dest=[t, t])
        obj["features"][0].update(event=-t, ready=-t)
        obj["decisions"][0].update(host="dest", at=t)
        assert audit(obj)["decisions"]["D"]["margin_ms"] == [4*t, 4*t]


def test_invalid_time():
    """拒绝布尔、浮点、超界与非有限时间字段。"""
    obj = trace()
    for bad in (True, 0.0, 10**9 + 1, -10**9 - 1, float("nan"), float("inf")):
        obj["decisions"][0]["at"] = bad
        reject(obj)


def test_clock_property():
    """固定种子逐世界直接计算跨主机余量与首个通过及失败见证。"""
    rng = random.Random(5202)
    for _ in range(48):
        obj = trace()
        lo, hi, t = rng.randrange(-48, 1), rng.randrange(1, 49), rng.randrange(-50, 51)
        obj["offset_ms"]["source"] = [lo, hi]
        obj["decisions"][0]["at"] = t
        result = audit(obj)["decisions"]["D"]
        assert result["margin_ms"] == [t-hi, t-lo]
        offsets = range(lo, hi+1)
        assert result["visible_count"] == sum(s <= t for s in offsets)
        for field, passes in (("pass_offset", True), ("fail_offset", False)):
            first = next(({"ref": 0, "source": s} for s in offsets if (s <= t) == passes), None)
            assert result[field] == first


def test_html_entities():
    """HTML 实体、标签、引号、孤立代理项由 ID 白名单在渲染前拒绝。"""
    obj = trace()
    for name in ("D&amp;", "D&#60;", 'D"', "D</script>", "D\ud800", "D中"):
        obj["decisions"][0]["id"] = name
        reject(obj, render)


def test_html_payload():
    """内嵌 JSON 可无损还原合法最长 ID 及其所有世界。"""
    obj = trace()
    name = "D" + "-_" * 15 + "1"
    obj["decisions"][0]["id"] = name
    html = render(obj)
    encoded = html.split('<script id="trace-data" type="application/json">')[1].split("</script>")[0]
    data = json.loads(encoded)
    assert "<" not in encoded and data["trace"] == obj and data["summary"] == audit(obj)
    assert [x["decisions"][name]["margin"] for x in data["worlds"]] == [2, 1, 0, -1, -2]


def test_unicode_path():
    """中文长路径含空格和特殊字符，CLI 生成原样离线页面。"""
    with TemporaryDirectory() as tmp:
        parent = Path(tmp) / ("录制 轨迹 &<>" * 10)
        parent.mkdir()
        src, dst = parent / "数据.json", parent / "子目录" / "时间轴.html"
        src.write_bytes(json.dumps(trace()).encode())
        p = cli("demo", src, "--out", dst)
        assert p.returncode == 0 and not p.stdout and not p.stderr
        assert dst.read_bytes() == render(trace()).encode("utf-8")


def test_cli_invalid():
    """空文件、无效 UTF-8、深嵌套及重复键均退出 2 且不输出 JSON。"""
    with TemporaryDirectory() as tmp:
        src = Path(tmp) / "input.json"
        for raw in (b"", b"\xc0\x80", b"[" * 3000 + b"]" * 3000, b'{"k":1,"k":1}'):
            src.write_bytes(raw)
            error(cli("audit", src))


def test_cli_golden():
    """合法轨迹含逾期决策仍退出 0，逐字节匹配黄金 JSON。"""
    p = cli("audit", "examples/main.json")
    assert p.returncode == 0 and not p.stderr
    assert p.stdout == Path("tests/golden/main.json").read_bytes()


def test_cli_preserve_input():
    """输出若指向输入本身或同一文件的别名，应报错并保留原始 JSON。"""
    with TemporaryDirectory() as tmp:
        src, dst = Path(tmp) / "trace.json", Path(tmp) / "alias.html"
        raw = json.dumps(trace()).encode()
        src.write_bytes(raw)
        dst.hardlink_to(src)
        for out in (src, dst):
            p = cli("demo", src, "--out", out)
            assert src.read_bytes() == raw, f"demo overwrote its JSON input, exit {p.returncode}"
            error(p)


def test_cli_output_failure():
    """输出管道读端提前关闭，CLI 仍按文件错误约定退出 2。"""
    reader, writer = os.pipe()
    os.close(reader)
    with os.fdopen(writer, "wb") as pipe:
        error(cli("audit", "examples/main.json", stdout=pipe))
