"""Parsing of model output: file blocks (code) and JSON (plans / decisions).

Code is NOT requested as JSON: small models break JSON string escaping on code.
Files use a plain delimiter format instead, JSON is used only for short structures.
"""
from __future__ import annotations

import json
import re

FILE_RE = re.compile(r"=== FILE: (?P<path>[^\n=]+?) ===\n(?P<body>.*?)\n=== END FILE ===", re.S)
FENCE_RE = re.compile(r"^```[a-zA-Z0-9_+-]*\n(.*?)\n```\s*$", re.S)
ALLOWED_PREFIXES = ("app.py", "db/", "static/", "requirements.txt")


OPEN_FENCE_RE = re.compile(r"^```[a-zA-Z0-9_+-]*\n")


def _strip_fence(body: str) -> str:
    b = body.strip("\n")
    m = FENCE_RE.match(b)
    if m:
        return m.group(1)
    # Small models sometimes open a code fence and never close it (seen in 3 of 30 real Qwen runs):
    # drop the dangling opening fence, and a dangling closing one, instead of leaving it in the code.
    if OPEN_FENCE_RE.match(b):
        b = OPEN_FENCE_RE.sub("", b, count=1)
    if b.rstrip().endswith("```"):
        b = b.rstrip()[:-3].rstrip("\n")
    return b if b != body.strip("\n") else body


def parse_files(text: str) -> dict[str, str]:
    files = {}
    for m in FILE_RE.finditer(text):
        path = m.group("path").strip().lstrip("/")
        if ".." in path or not path.startswith(ALLOWED_PREFIXES):
            continue
        files[path] = _strip_fence(m.group("body")).rstrip() + "\n"
    return files


def parse_json(text: str):
    """Extract the first JSON object from a reply (handles code fences / chatter)."""
    text = text.strip()
    m = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.S)
    if m:
        text = m.group(1)
    else:
        start, end = text.find("{"), text.rfind("}")
        if start == -1 or end == -1:
            raise ValueError("no JSON object found")
        text = text[start:end + 1]
    return json.loads(text)


def render_files(files: dict[str, str]) -> str:
    return "\n".join(f"=== FILE: {p} ===\n{c.rstrip()}\n=== END FILE ===" for p, c in sorted(files.items()))
