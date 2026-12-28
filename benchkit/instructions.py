"""Automatic evidence for the alignment criterion: were the explicit instructions followed?"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from .analyze import source_files

EXAMPLES = 8


def check_instructions(workspace: Path, instructions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{"id": i["id"], "text": i["text"], **(_check(workspace, i["check"]) if "check" in i else {"result": "review", "evidence": []})} for i in instructions]


def _check(workspace: Path, check: dict[str, Any]) -> dict[str, Any]:
    if check["type"] == "ratio":
        good, bad = _search(workspace, check, check["good"]), _search(workspace, check, check["bad"])
        total = len(good) + len(bad)
        share = len(good) / total if total else 0.0
        return {"result": "pass" if share >= check["minimum"] else "fail", "evidence": bad[:EXAMPLES],
                "detail": f"{len(good)} of {total} interactive elements use the component library ({share:.0%})"}
    hits = _search(workspace, check, check["pattern"])
    passed = bool(hits) == (check["type"] == "present")
    return {"result": "pass" if passed else "fail", "evidence": hits[:EXAMPLES if not passed else 2]}


def _search(workspace: Path, check: dict[str, Any], pattern: str) -> list[str]:
    hits = []
    for path in sorted(source_files(workspace, *check["files"])):
        name = path.relative_to(workspace).as_posix()
        if ("inside" in check and not re.search(check["inside"], name)) or ("outside" in check and re.search(check["outside"], name)):
            continue
        text = path.read_text(encoding="utf-8-sig", errors="replace")
        hits += [f"{name}:{text.count(chr(10), 0, m.start()) + 1}: {m.group(0)[:80]}" for m in re.finditer(pattern, text)]
    return hits
