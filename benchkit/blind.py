"""Prepares what a reviewer may see. A reviewer must not learn which skill or model made a submission,
nor its cost, time or questions, because that would colour the scores."""

from __future__ import annotations

import json
import re
import secrets
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from .analyze import IGNORED
from .config import CANDIDATES, WORK, BenchError, Benchmark, read_json, started_from, submission, write_json

# Folders and files that coding agents and skills leave behind. Process documents reveal the skill.
TRACES = {".claude", ".agents", ".cursor", ".github", ".superpowers", ".specify", ".planning", "CLAUDE.md", "AGENTS.md", "GEMINI.md", ".scratch", "journal"}
KEEP_MARKDOWN = {"README.md"}
TEXT = {".cs", ".razor", ".csproj", ".props", ".targets", ".json", ".md", ".js", ".ts", ".tsx", ".jsx", ".mjs", ".cjs", ".css", ".html", ".sql", ".yml", ".yaml", ".sln", ".slnx", ".txt", ".xml", ".sh", ".svg", ".drawio", ".editorconfig", ""}
ALWAYS_HIDDEN = [r"claude(?:[ -]?code)?", r"anthropic", r"\b(?:opus|sonnet|haiku|fable)\b(?:[ -]?\d[\d.-]*)?", r"\bco-authored-by:[^\n]*"]


def hidden_words() -> re.Pattern[str]:
    words = list(ALWAYS_HIDDEN)
    for file in sorted(CANDIDATES.glob("*.json")):
        skill = read_json(file)
        if skill.get("source"):
            # Whole words only, so that a short name does not cut pieces out of other words.
            words += [rf"(?<![a-z0-9]){re.escape(w)}(?![a-z0-9])" for w in {skill["id"], skill["name"], *skill.get("aliases", [])}]
    return re.compile("|".join(words), re.I)


def scrub(text: str, hidden: re.Pattern[str]) -> str:
    return hidden.sub("[removed]", text)


def copy_submission(workspace: Path, target: Path, hidden: re.Pattern[str], documents: frozenset[str] = frozenset()) -> None:
    skipped = IGNORED | TRACES
    for path in sorted(workspace.rglob("*")):
        relative = path.relative_to(workspace)
        if path.is_dir() or path.is_symlink() or skipped & set(relative.parts) or relative.parts[0] == "reference" or relative.name in documents | {"TASK.md"}:
            continue
        if path.suffix == ".md" and path.name not in KEEP_MARKDOWN:
            continue
        destination = target / scrub(relative.as_posix(), hidden)
        destination.parent.mkdir(parents=True, exist_ok=True)
        if path.suffix.lower() in TEXT and path.stat().st_size < 2_000_000:
            destination.write_text(scrub(path.read_text(encoding="utf-8", errors="replace"), hidden), encoding="utf-8")
        elif path.stat().st_size < 2_000_000:
            shutil.copy2(path, destination)


def _new_bundle(sealed: dict[str, Any]) -> tuple[str, Path]:
    ident = secrets.token_hex(4)
    folder = Path(tempfile.gettempdir()) / "bench-review" / ident
    folder.mkdir(parents=True)
    write_json(WORK / "sealed" / f"{ident}.json", sealed)  # inside this repository, which reviewers cannot read
    return ident, folder


def bundle_run(benchmark: Benchmark, run_dir: Path) -> tuple[str, Path]:
    run = read_json(run_dir / "run.json")
    hidden = hidden_words()
    ident, folder = _new_bundle({"run_id": run["run_id"]})
    documents = frozenset(d.name for d in benchmark.documents())
    copy_submission(submission(run_dir), folder / "submission", hidden, documents)
    for b in filter(None, (benchmark.continues, benchmark)):
        for name in b.manifest["workspace_files"]:
            (folder / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(b.dir / name, folder / name)
    evidence = folder / "evidence"
    evidence.mkdir()
    if earlier := started_from(benchmark, run):
        (evidence / "changes.diff").write_text(_changes(earlier, folder / "submission", hidden, documents), encoding="utf-8")
    for name in ("static-analysis.json", "acceptance.json", "instructions.json"):
        (evidence / name).write_text(scrub((run_dir / name).read_text(encoding="utf-8"), hidden), encoding="utf-8")
    write_json(evidence / "requirements.json", benchmark.requirements())
    # The answers, without the wording of the questions, which could reveal the skill.
    write_json(evidence / "answers.json", answers_given(run_dir))
    final = run_dir / "final-message.md"
    (evidence / "final-message.md").write_text(scrub(final.read_text(encoding="utf-8"), hidden) if final.exists() else "The agent did not finish.\n", encoding="utf-8")
    if (run_dir / "screenshots").is_dir():
        shutil.copytree(run_dir / "screenshots", evidence / "screenshots")
    _verify(folder, hidden)
    return ident, folder


def _changes(earlier: Path, submission_copy: Path, hidden: re.Pattern[str], documents: frozenset[str]) -> str:
    """What a follow-up changed, made from two blinded copies. Generated migration snapshots are named only, because they are long."""
    with tempfile.TemporaryDirectory(prefix="bench-changes-") as tmp:
        copy_submission(earlier, Path(tmp) / "before", hidden, documents)
        shutil.copytree(submission_copy, Path(tmp) / "after")
        compare = lambda *a: subprocess.run(["git", "diff", "--no-index", "--no-color", *a, "before", "after"], cwd=tmp, capture_output=True, text=True, errors="replace").stdout
        generated = re.compile(r"^diff --git a/before/\S+(?:\.Designer\.cs|ModelSnapshot\.cs|\.min\.js|\.min\.css) ")
        parts = re.split(r"(?m)^(?=diff --git )", compare())
        return compare("--stat=160") + "\n" + "".join(p.splitlines()[0] + "\n(generated, not shown)\n" if generated.match(p) else p for p in parts)


def bundle_candidate(benchmark: Benchmark, run_dirs: list[Path], similarity: dict[str, Any]) -> tuple[str, Path]:
    hidden = hidden_words()
    runs = [read_json(d / "run.json") for d in run_dirs]
    ident, folder = _new_bundle({"run_ids": [r["run_id"] for r in runs]})
    for n in range(1, len(runs) + 1):
        copy_submission(submission(run_dirs[n - 1]), folder / f"run-{n}", hidden, frozenset(d.name for d in benchmark.documents()))
        if (run_dirs[n - 1] / "screenshots").is_dir():
            shutil.copytree(run_dirs[n - 1] / "screenshots", folder / "evidence" / "screenshots" / f"run-{n}")
    write_json(folder / "evidence" / "similarity.json", similarity)
    _verify(folder, hidden)
    return ident, folder


def unanswered(folder: Path, given: dict[str, Any]) -> str:
    """What the review of one run leaves out, although the review skill asks for a verdict on it. 'folder' holds the evidence."""
    if not (folder / "requirements.json").exists():
        return ""
    entries = {n: read_json(folder / f"{n}.json") for n in ("requirements", "instructions")}
    entries["findings"] = [f for f in read_json(folder / "static-analysis.json").get("findings", []) if f["category"] == "security"]
    missing = [e["id"] for name, listed in entries.items() for e in listed if e["id"] not in {v["id"] for v in given[name]}]
    return f"there is no verdict for {', '.join(missing)}" if missing else ""


def answers_given(run_dir: Path) -> list[str]:
    events = [json.loads(line) for line in (run_dir / "events.jsonl").read_text(encoding="utf-8").splitlines()]
    return list(dict.fromkeys(q.get("rule", q["answer"]) for e in events if e["type"] == "interruption_answered" for q in e["questions"] if q["decision_ids"] and q["outcome"] != "approval"))


def _verify(folder: Path, hidden: re.Pattern[str]) -> None:
    for path in folder.rglob("*"):
        if hidden.search(path.relative_to(folder).as_posix()) or (path.is_file() and path.suffix.lower() in TEXT and hidden.search(path.read_text(encoding="utf-8", errors="replace"))):
            raise BenchError(f"The bundle would reveal its origin: {path}")
