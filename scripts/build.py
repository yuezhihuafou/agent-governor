"""Stage in private temporary directories and publish only fully checked artifacts."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import tomllib

from agent_governor import __version__
from . import ood, regression
from .measure import measure
from .privacy import scan
from .render import render
from .replay import check, dump


def build(root, units, privacy_hits):
    target = root / "results"
    metrics = measure(target)
    metrics["ood"] = ood.measure()
    metrics["privacy_hits"] = privacy_hits
    metrics["tests"] = dict(units=units, boundary={}, original_units=regression.V11_COUNT)
    # The HTML escaping probe needs a trial render before counts are final.
    path = target / "v12_metrics.json"
    dump(path, metrics)
    metrics["tests"]["boundary"] = regression.probes(target)
    dump(path, metrics)
    render(root)
    scan(root)
    return {p.relative_to(root): p.read_bytes() for p in root.rglob("*") if p.is_file()}


def main():
    privacy_hits = scan()
    project = tomllib.loads(Path("pyproject.toml").read_text("utf-8"))["project"]
    check(project["version"] == __version__ and project["dependencies"] == [], "metadata drift")
    units = regression.units()
    with TemporaryDirectory(dir=".", prefix=".work-") as first, \
            TemporaryDirectory(dir=".", prefix=".work-") as second:
        a = build(Path(first), units, privacy_hits)
        b = build(Path(second), units, privacy_hits)
        drift = [str(p) for p in a.keys() | b.keys() if a.get(p) != b.get(p)]
        check(not drift, f"independent builds disagree: {drift}")
        print(f"Rebuilt {len(a)} artifacts twice, byte differences: 0")
        for path, data in a.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            if not path.is_file() or path.read_bytes() != data:
                os.replace(Path(first) / path, path)
        check(all(p.read_bytes() == data for p, data in a.items()), "publish drift")
    scan()
    print(f"Passed {sum(units.values())} unit tests, "
          f"{sum(len(v['probes']) for v in regression.REQUIRED.values())} boundary probes")


if __name__ == "__main__":
    main()
