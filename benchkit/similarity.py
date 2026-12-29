"""Objective evidence for the repeatability criterion: how alike are the solutions of repeated runs?

Each aspect is compared pairwise and averaged, from 0 (nothing in common) to 1 (identical).
"""

from __future__ import annotations

import re
from itertools import combinations
from pathlib import Path
from statistics import mean
from typing import Any, Callable

from .analyze import source_files
from .config import read_json

SHINGLE = 7  # tokens


def fingerprint(workspace: Path) -> dict[str, set[str]]:
    code = [p for p in source_files(workspace, ".cs", ".razor", ".ts", ".tsx") if "Migrations" not in p.parts]
    text = {p: p.read_text(encoding="utf-8-sig", errors="replace") for p in code}
    joined = "\n".join(text.values())
    projects = "\n".join(p.read_text(encoding="utf-8-sig", errors="replace") for p in source_files(workspace, ".csproj", ".props"))
    migrations = "\n".join(p.read_text(encoding="utf-8-sig", errors="replace") for p in source_files(workspace, ".cs", ".sql") if "Snapshot" not in p.name and "Designer" not in p.name and "Migrations" in p.parts)
    npm = [read_json(p) for p in source_files(workspace, "package.json")]
    return {
        "projects": {p.stem for p in source_files(workspace, ".csproj")} | {p["name"] for p in npm if "name" in p},
        "packages": set(re.findall(r'<PackageReference\s+Include="([^"]+)"', projects)) | {name for p in npm for kind in ("dependencies", "devDependencies", "peerDependencies") for name in p.get(kind, {})},
        "files": {p.name for p in code},
        "types": set(re.findall(r"\b(?:class|record(?:\s+struct)?|struct|interface|enum)\s+([A-Z]\w+)", joined)),
        "endpoints": _endpoints(joined),
        "tables": {t.lower() for t in re.findall(r'CreateTable\(\s*name:\s*"(\w+)"', migrations) + re.findall(r'CREATE TABLE(?: IF NOT EXISTS)?\s+"?(\w+)', migrations, re.I)},
        "columns": {c.lower() for c in re.findall(r"(\w+)\s*=\s*table\.Column<", migrations)},
        "components": set(re.findall(r"<(Fluent\w+)", joined)),
        "code": _shingles(joined),
    }


def _endpoints(code: str) -> set[str]:
    found = {f"{verb.upper()} {route}" for verb, route in re.findall(r'\.Map(Get|Post|Put|Patch|Delete)\(\s*"([^"]*)"', code)}
    found |= {f"{verb.upper()} {route}" for verb, route in re.findall(r'\[Http(Get|Post|Put|Patch|Delete)(?:\("([^"]*)"\))?\]', code)}
    return {re.sub(r"\{[^}]*\}", "{}", e).rstrip("/").lower() for e in found}


def _shingles(code: str) -> set[str]:
    code = re.sub(r"//[^\n]*|/\*.*?\*/|@\*.*?\*@", " ", code, flags=re.S)
    code = re.sub(r'"(?:\\.|[^"\\\n])*"', '"s"', code)
    tokens = re.findall(r"\w+|[^\w\s]", code)
    return {" ".join(tokens[i:i + SHINGLE]) for i in range(len(tokens) - SHINGLE + 1)}


def jaccard(a: set[str], b: set[str]) -> float | None:
    return len(a & b) / len(a | b) if a | b else None


def compare(workspaces: list[Path], acceptance: list[dict[str, bool]] | None = None, decisions: list[set[str]] | None = None) -> dict[str, Any]:
    if len(workspaces) < 2:
        raise ValueError("Repeatability needs at least two runs")
    prints = [fingerprint(w) for w in workspaces]
    aspects = {name: _pairwise([p[name] for p in prints], jaccard) for name in prints[0]}
    if acceptance:
        aspects["behaviour"] = _pairwise(acceptance, lambda a, b: sum(a.get(k) == b.get(k) for k in a.keys() | b.keys()) / len(a.keys() | b.keys()) if a or b else None)
    if decisions:
        aspects["questions_asked"] = _pairwise(decisions, jaccard)
    known = [v for v in aspects.values() if v is not None]
    return {
        "runs": len(workspaces),
        "mean_similarity": round(mean(known), 3),
        "aspects": aspects,
        "differences": {name: _differences([p[name] for p in prints]) for name in ("projects", "packages", "endpoints", "tables", "components")},
    }


def _pairwise(items: list[Any], measure: Callable[[Any, Any], float | None]) -> float | None:
    values = [v for a, b in combinations(items, 2) if (v := measure(a, b)) is not None]
    return round(mean(values), 3) if values else None


def _differences(sets: list[set[str]]) -> dict[str, list[str]]:
    shared = set.intersection(*sets)
    return {"in_all": sorted(shared), **{f"only_some_{n}": sorted(s - shared) for n, s in enumerate(sets, 1)}}
