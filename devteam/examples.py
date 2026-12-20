"""Public example sessions: part of the project description every agent sees, and replayed by the build check.

They are happy-path only. The hidden acceptance tests (validation, ordering, error cases, ...) stay held out.
"""
from __future__ import annotations

import json


def render_examples(examples: list[dict]) -> str:
    lines = ["EXAMPLE SESSION (your build is checked by replaying these requests in order on an empty database;",
             "{name} means a value saved from an earlier response):"]
    for i, s in enumerate(examples, 1):
        line = f"{i}. {s['method']} {s['path']}"
        if "json" in s:
            line += f" with {json.dumps(s['json'])}"
        line += f" -> expect status {s.get('expect_status', 200)}"
        if s.get("expect_json"):
            line += f", response contains {json.dumps(s['expect_json'])}"
        if s.get("save"):
            line += "; " + ", ".join(f"save response field '{f}' as {{{v}}}" for v, f in s["save"].items())
        lines.append(line)
    return "\n".join(lines)
