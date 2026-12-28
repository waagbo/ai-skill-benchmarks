"""Static analysis of a submission. Evidence for the reviewers, never a score of its own (docs/static-analysis.md)."""

from __future__ import annotations

import csv
import io
import json
import os
import re
import shutil
import subprocess
import tempfile
from collections import Counter
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

from .config import CACHE, ROOT, BenchError

TOOLS = ROOT / "tools" / "static-analysis"
ENV = {**os.environ, "DOTNET_CLI_TELEMETRY_OPTOUT": "1", "DOTNET_NOLOGO": "1", "ASPIRE_CLI_TELEMETRY_OPTOUT": "true", "SEMGREP_SEND_METRICS": "off", "SEMGREP_ENABLE_VERSION_CHECK": "0"}
IGNORED = {"bin", "obj", "node_modules", ".git", ".claude", ".worktrees", ".vs", "TestResults"}
COMPLEX = 15  # cyclomatic complexity above which a method counts as complex

# Security rules of the three Roslyn sources. Everything else they report is code quality.
SECURITY_RULE = re.compile(r"^(SCS\d+|CA(2100|21[0-5]\d|23\d\d|30\d\d|31\d\d|5\d{3})|EF100[23]|S(2068|2070|2077|2092|2115|2245|2255|2257|2612|2755|3330|3649|3884|4036|42\d\d|4423|4426|4433|45\d\d|4790|4792|4830|50\d\d|51\d\d|5332|534\d|5443|5445|554\d|565\d|569\d|57\d\d|6350|6377|641\d|6418|6444|678\d|6931))$")


def run(command: list[str], cwd: Path, timeout: int = 900) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(command, cwd=cwd, env=ENV, capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError as e:
        raise BenchError(f"{command[0]} is not installed. See README.md, Requirements.") from e


def source_files(root: Path, *suffixes: str) -> list[Path]:
    return [p for p in root.rglob("*") if p.suffix in suffixes and p.is_file() and not IGNORED & set(p.relative_to(root).parts)]


def analyze(workspace: Path, build_target: str | None = None, baseline_advisories: list[str] | None = None) -> dict[str, Any]:
    """Works on a copy, so the submission stays as the agent left it."""
    with tempfile.TemporaryDirectory(prefix="bench-analysis-") as tmp:
        copy = Path(tmp) / "src"
        shutil.copytree(workspace, copy, ignore=shutil.ignore_patterns(*IGNORED), symlinks=True)
        build, roslyn = roslyn_findings(copy, build_target)
        findings = _number(_deduplicate([*roslyn, *semgrep_findings(copy)]))
        packages = vulnerable_packages(copy, set(baseline_advisories or [])) if build["succeeded"] else []
        complexity = complexity_of(copy)
        code = sum(f["code_lines"] for f in complexity["files"]) or 1
        by_category = Counter(f["category"] for f in findings)
        return {
            "build": build,
            "summary": {
                "code_lines": code,
                "security_findings": by_category["security"],
                "quality_findings": by_category["quality"],
                "quality_findings_per_1000_lines": round(by_category["quality"] / code * 1000, 1),
                "compiler_warnings": by_category["compiler"],
                "suppressed": sum(f["suppressed"] for f in findings),
                "vulnerable_packages": sum(not p["baseline"] for p in packages),
                **{k: complexity[k] for k in ("methods", "average_complexity", "highest_complexity", "complex_methods", "longest_method")},
            },
            "findings": findings,
            "vulnerable_packages": packages,
            "most_complex_methods": complexity["top"],
        }


def roslyn_findings(root: Path, target: str | None) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    if not source_files(root, ".csproj"):
        return {"succeeded": False, "errors": ["No C# project found"]}, []
    analyzers = _restore_analyzers()
    sarif = root.parent / "sarif"
    sarif.mkdir()
    targets = [target] if target else [str(p.relative_to(root)) for p in source_files(root, ".csproj")]
    errors: list[str] = []
    for t in targets:
        result = run(["dotnet", "build", t, "--no-incremental", "-v", "quiet",
                      f"-p:CustomAfterMicrosoftCommonTargets={TOOLS / 'inject.targets'}", f"-p:BenchSarifDir={sarif}", f"-p:BenchAnalyzerDir={analyzers}",
                      "-p:AnalysisModeSecurity=All", "-p:AnalysisLevel=latest-recommended", "-p:TreatWarningsAsErrors=false"], root)
        if result.returncode:
            errors += [line.strip() for line in result.stdout.splitlines() if re.search(r": error ", line)] or [result.stdout[-600:] + result.stderr[-600:]]
    findings = [f for file in sorted(sarif.glob("*.sarif")) for f in _read_sarif(file, root)]
    return {"succeeded": not errors, "errors": sorted(set(errors))[:20]}, findings


def _restore_analyzers() -> Path:
    folder = CACHE / "analyzers"
    if not (folder / "sonaranalyzer.csharp").exists() or not (folder / "securitycodescan.vs2019").exists():
        result = run(["dotnet", "restore", str(TOOLS / "analyzers.csproj")], TOOLS)
        if result.returncode:
            raise BenchError("Could not download the analyzers:\n" + result.stdout[-1000:])
    return folder


def _read_sarif(file: Path, root: Path) -> list[dict[str, Any]]:
    findings = []
    for sarif_run in json.loads(file.read_text(encoding="utf-8-sig")).get("runs", []):
        for r in sarif_run.get("results", []):
            if not r.get("locations"):
                continue
            place = r["locations"][0]["physicalLocation"]
            path = Path(unquote(urlparse(place["artifactLocation"]["uri"]).path))
            if root not in path.parents or IGNORED & set(path.relative_to(root).parts):
                continue  # generated code
            rule = r["ruleId"]
            if r.get("level") == "note" and not SECURITY_RULE.match(rule):
                continue
            findings.append({
                "tool": "SecurityCodeScan" if rule.startswith("SCS") else "SonarAnalyzer" if re.match(r"S\d", rule) else "Roslyn",
                "rule": rule,
                "category": "security" if SECURITY_RULE.match(rule) else "compiler" if rule.startswith(("CS", "ASPIRE")) else "quality",
                "file": path.relative_to(root).as_posix(), "line": place["region"]["startLine"],
                "message": r["message"]["text"][:300], "suppressed": bool(r.get("suppressions")),
            })
    return findings


def semgrep_findings(root: Path) -> list[dict[str, Any]]:
    result = run(["semgrep", "scan", "--metrics", "off", "--disable-version-check", "--no-git-ignore", "--config", str(TOOLS / "semgrep"),
                  *(f"--exclude={i}" for i in IGNORED), "--json", "--quiet", "."], root)
    if not result.stdout.strip():
        raise BenchError("semgrep failed: " + result.stderr[-600:])
    return [{
        "tool": "Semgrep", "rule": r["check_id"].split(".")[-1], "category": r["extra"].get("metadata", {}).get("category", "security"),
        "file": Path(r["path"]).as_posix(), "line": r["start"]["line"], "message": r["extra"]["message"][:300], "suppressed": bool(r["extra"].get("is_ignored")),
    } for r in json.loads(result.stdout)["results"]]


def vulnerable_packages(root: Path, baseline: set[str]) -> list[dict[str, Any]]:
    found: dict[tuple[str, str], dict[str, Any]] = {}
    for project in source_files(root, ".csproj"):
        result = run(["dotnet", "list", str(project), "package", "--vulnerable", "--include-transitive", "--format", "json"], root)
        try:
            report = json.loads(result.stdout[result.stdout.index("{"):])
        except ValueError:
            continue
        for framework in (f for p in report.get("projects", []) for f in p.get("frameworks", [])):
            for kind in ("topLevelPackages", "transitivePackages"):
                for package in framework.get(kind, []):
                    for v in package.get("vulnerabilities", []):
                        advisory = v["advisoryurl"].rsplit("/", 1)[-1]
                        found[(package["id"], advisory)] = {"package": package["id"], "version": package["resolvedVersion"], "severity": v["severity"],
                                                            "advisory": advisory, "direct": kind == "topLevelPackages", "baseline": advisory in baseline}
    return list(found.values())


def complexity_of(root: Path) -> dict[str, Any]:
    # EF Core writes the migrations, so their size says nothing about the submission.
    result = run(["lizard", "-l", "csharp", "--csv", *(f"-x*/{i}/*" for i in IGNORED), "-x*/Migrations/*", "."], root)
    methods = [{"name": r[7], "file": r[6].removeprefix("./"), "line": int(r[9]), "complexity": int(r[1]), "lines": int(r[0])}
               for r in csv.reader(io.StringIO(result.stdout)) if len(r) >= 11 and r[0].isdigit()]
    files = [{"file": p.relative_to(root).as_posix(), "code_lines": _code_lines(p)} for p in source_files(root, ".cs", ".razor") if "Migrations" not in p.parts]
    ccn = [m["complexity"] for m in methods]
    return {
        "files": files, "methods": len(methods),
        "average_complexity": round(sum(ccn) / len(ccn), 2) if ccn else None,
        "highest_complexity": max(ccn, default=None),
        "complex_methods": sum(c > COMPLEX for c in ccn),
        "longest_method": max((m["lines"] for m in methods), default=None),
        "top": sorted(methods, key=lambda m: (-m["complexity"], m["name"]))[:10],
    }


def _code_lines(path: Path) -> int:
    lines = (line.strip() for line in path.read_text(encoding="utf-8-sig", errors="replace").splitlines())
    return sum(1 for line in lines if line and not line.startswith(("//", "@*", "*")))


def _deduplicate(findings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    unique = {(f["rule"], f["file"], f["line"]): f for f in findings}
    return sorted(unique.values(), key=lambda f: ({"security": 0, "quality": 1}.get(f["category"], 2), f["file"], f["line"], f["rule"]))


def _number(findings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{"id": f"F{n:03}", **f} for n, f in enumerate(findings, 1)]


# --- calibration -------------------------------------------------------------------------------

def calibrate() -> dict[str, Any]:
    """Measures the tools against the planted defects in tools/static-analysis/calibration."""
    sample = TOOLS / "calibration" / "PlantedSample"
    report = analyze(sample)
    if not report["build"]["succeeded"]:
        raise BenchError("The calibration sample does not build: " + str(report["build"]["errors"]))
    regions = _regions(sample)
    rows, tools = {}, ("Roslyn", "SonarAnalyzer", "SecurityCodeScan", "Semgrep", "NuGet audit", "Lizard")
    for kind, name, file, start, end in regions:
        # A security defect counts as found only if a security rule reports it, not some style rule on the same line.
        category = "quality" if file == "Quality.cs" else "security"
        rules: dict[str, set[str]] = {}
        for f in report["findings"]:
            if f["file"] == file and start <= f["line"] <= end and f["category"] == category:
                rules.setdefault(f["tool"], set()).add(f["rule"])
        hits = {tool: ", ".join(sorted(found)) for tool, found in rules.items()}
        if any(m["file"] == file and start <= m["line"] <= end and m["complexity"] > COMPLEX for m in report["most_complex_methods"]):
            hits["Lizard"] = "complexity"
        rows[f"{kind} {name}"] = hits
    rows["PLANT vulnerable-package"] = {"NuGet audit": p["advisory"] for p in report["vulnerable_packages"]}
    return {"tools": tools, "rows": rows}


def _regions(sample: Path) -> list[tuple[str, str, str, int, int]]:
    regions = []
    for path in sorted(source_files(sample, ".cs", ".razor")):
        start = None
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if m := re.search(r"(PLANT|SAFE) ([\w-]+)", line):
                start = (m[1], m[2], n)
            elif re.search(r"(//|@\*) END\b", line) and start:
                regions.append((start[0], start[1], path.relative_to(sample).as_posix(), start[2], n))
                start = None
    return regions
