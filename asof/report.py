"""Render an offline timeline from the same pass that computes the audit."""

from importlib.resources import files
import json

from .audit import Offset, Reading, analyze
from .model import validate


def render(data: dict) -> str:
    """Embed exact readings. The viewer never has to walk the dependency graph."""
    worlds = []
    paths = {}

    def collect(offset: Offset, rows: dict[str, Reading], visible: int) -> None:
        decisions = {}
        for key, row in rows.items():
            # A deep path can recur in thousands of worlds. Store it only once.
            decisions[key] = {
                "at": row.at,
                "event": row.event,
                "ready": row.ready,
                "margin": row.margin,
                "path": paths.setdefault(row.path, len(paths)),
            }
        worlds.append({"offset": offset, "visible": visible, "decisions": decisions})

    summary = analyze(validate(data), collect)
    payload = {"trace": data, "summary": summary, "worlds": worlds, "paths": list(paths)}
    encoded = json.dumps(payload, separators=(",", ":"), sort_keys=True)
    template = files("asof").joinpath("timeline.html").read_text(encoding="utf-8")
    return template.replace("{{TRACE_DATA}}", encoded.replace("<", r"\u003c"))
