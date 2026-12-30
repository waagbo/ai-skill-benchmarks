"""Publishes finished runs in a repository of their own: one branch per run, and an index on the main branch.

A branch has what people want to look at: the code that the agent left, screenshots, checks, reviews and scores, and the questions with their
answers. The logs are cleaned first: see clean_log in transfer.py. Model names become placeholders. Nothing is pushed from here."""

from __future__ import annotations

import gzip
import json
import os
import re
import subprocess
import tarfile
import tempfile
from collections import defaultdict
from pathlib import Path
from typing import Any

from .config import BENCHMARKS, RESULTS, ROOT, BenchError, Benchmark, criteria, read_json, write_json
from .report import EFFORT, load_runs, parts
from .scoring import measured_scores
from .transfer import BLOB, SECRET, TEXT, TRANSCRIPT, _convert, _Names, clean_log, transcript

NOT_COUNTED = ". The last {} do not count at the moment, because not every run has them"
FILES = {
    "judgement.json": "The scores with the reasons of every reviewer, combined",
    "metrics.json": "Time by activity, questions, interruptions, tokens and cost",
    "acceptance.json": "The automatic checks of the running application",
    "static-analysis.json": "What the analyzers found in the code",
    "instructions.json": "The explicit instructions that the reviewers checked",
    "final-message.md": "What the agent wrote when it was done",
    "run.json": "The skill with its version, the effort and the settings of the harness",
}
LOGS = {
    "events.jsonl": "What the harness saw, step by step, with times",
    "events-uncorrected.jsonl": "The same log before a mistake of the harness in it was corrected",
    TRANSCRIPT: "Everything the agent wrote, ran and read. Compressed, one JSON object per line. `zcat transcript.jsonl.gz` shows it",
}
OUTCOMES = {
    "default_accepted": "the agent's suggestion was right", "alternative_chosen": "another option was chosen", "corrected": "the suggestion was corrected", "open_question": "there was no suggestion",
    "delegated": "left to the agent", "approval": "approved", "contradiction": "corrected, because it went against the task",
}


def _git(repository: Path, *args: str, **env: str) -> str:
    done = subprocess.run(["git", "-c", "core.autocrlf=false", *args], cwd=repository, env={**os.environ, **env}, capture_output=True, text=True)
    if done.returncode:
        raise BenchError(f"git {args[0]} failed: {done.stderr.strip()}")
    return done.stdout.strip()


def branch_of(run: dict[str, Any]) -> str:
    """Without the model, because its name must not be in the repository."""
    return f"{run['benchmark']['id']}/{run['candidate']['skill']}/{run['run_id'][:15]}"


def questions(events: list[dict[str, Any]]) -> str:
    """Every time the agent waited for the human, in words."""
    out, number = ["# Questions and answers", "", "Every answer comes from a fixed list, so that every agent gets the same answer to the same question."], 0
    for e in events:
        if e["type"] != "interruption_answered":
            continue
        number += 1
        out += ["", f"## {number}. After {e['t'] / 60:.0f} minutes", ""]
        for q in e["questions"]:
            if q["outcome"] == "instruction":
                out.append(f"The human typed the next command: `{q['answer']}`")
                continue
            out += [f"**{' '.join(q['text'].split())}**", *(f"- {o}" for o in q.get("options", [])), "", f"> {' '.join(q['answer'].split())}", "", f"*Result: {OUTCOMES.get(q['outcome'], q['outcome'])}.*", ""]
    if not number:
        out += ["", "The agent asked nothing."]
    return "\n".join(out).rstrip() + "\n"


def _facts(benchmark: Benchmark, run: dict[str, Any], folder: Path) -> dict[str, Any]:
    metrics, judged, acceptance = (read_json(folder / f"{n}.json") for n in ("metrics", "judgement", "acceptance"))
    scores = {k: s["score"] for k, s in judged["scores"].items()}
    accuracy = metrics["interaction"]["question_accuracy"]
    effort = run["candidate"]["requested_effort"] or "default"
    waiting = len(list((folder / "reviews").glob("reviewer-*.json"))) - max(len(s["scores"]) for s in judged["scores"].values())
    return {
        "waiting_reviews": max(0, waiting), "scores": judged["scores"], **parts({**scores, **measured_scores(metrics, benchmark.manifest["curves"])}), "effort": EFFORT.get(effort, effort.title()),
        "agent": metrics["time"]["agent_seconds"] / 60, "developer": metrics["interaction"]["developer_seconds"] / 60, "interruptions": metrics["interaction"]["interruptions"],
        "questions": metrics["interaction"]["questions"], "accuracy": "–" if accuracy is None else f"{accuracy * 100:.0f}%", "cost": metrics["cost"]["cost_usd"], "checks": f"{acceptance['passed']} of {acceptance['total']}",
    }


def _readme(benchmark: Benchmark, run: dict[str, Any], facts: dict[str, Any], picture: str | None, left_out: str | None, logs: list[str], index: str, harness: str) -> str:
    names = {c["id"]: c["name"] for c in criteria(benchmark)["criteria"]}
    start = benchmark.manifest["acceptance"].get("start")
    needs = benchmark.manifest["acceptance"].get("requires", [])
    lines = [
        f"# {benchmark.manifest['name']}, built with {run['candidate']['skill_name']}" if run["candidate"]["skill"] != "baseline" else f"# {benchmark.manifest['name']}, built without a skill", "",
        f"One run of the test case [{benchmark.id}]({harness}/tree/HEAD/benchmarks/{benchmark.id}) from {run['started'][:10]}. An AI agent wrote the application in [`app/`](app). [All runs]({index})", "",
        *([f"![The application]({picture})", ""] if picture else []),
        *([f"> This run is not in the report. {left_out}.", ""] if left_out else []),
        *([f"> It goes on from the application of the run `{run['started_from'][:15]}`.", ""] if run.get("started_from") else []),
        *([f"> It shares its application with the run `{run['taken_from'][:15]}`, which has one more step at the end. The transcript is there too.", ""] if isinstance(run.get("taken_from"), str) else []),
        "## Result", "", "| | |", "| --- | --- |",
        f"| Quality | {facts['quality']:.1f} of 100 |", f"| Efficiency | {facts['efficiency']:.1f} of 100 |", f"| Checks passed | {facts['checks']} |", f"| Effort level | {facts['effort']} |",
        f"| Agent time | {facts['agent']:.0f} minutes |", f"| Developer time | {facts['developer']:.1f} minutes |", f"| Interruptions | {facts['interruptions']} |", f"| Questions | {facts['questions']}, the suggestion was right in {facts['accuracy']} |", f"| Cost | {facts['cost']:.2f} US dollars |", "",
        "| Criterion | Score | Lowest and highest review |", "| --- | --- | --- |",
        *(f"| {names.get(k, k)} | {s['score']:.1f} | {min(s['scores']):g} to {max(s['scores']):g} |" for k, s in facts["scores"].items()), "",
        "## What is here", "", "| | |", "| --- | --- |", "| [`app/`](app) | The code as the agent left it |", "| [`screenshots/`](screenshots) | Pictures from the automatic checks |", f"| [`reviews/`](reviews) | Every blind review{NOT_COUNTED.format(facts['waiting_reviews']) if facts['waiting_reviews'] else ''} |",
        "| [`questions.md`](questions.md) | What the agent asked, and the answers |", *(f"| [`{f}`]({f}) | {text} |" for f, text in (FILES | {f: t for f, t in LOGS.items() if f in logs}).items()), "",
        "Texts such as `@@model-1@@` stand for the names of models, and `[private]` for a personal detail.", "",
    ]
    if start:
        lines += ["## Try it", "", f"In `app/`{', with Docker running' if 'docker' in needs else ''}:", "", "```bash", " ".join(start), "```", "", f"`app/README.md` says more, if the agent wrote one. The application was made for a test, so do not put it on the internet.", ""]
    return "\n".join(lines)


def _collect(benchmark: Benchmark, run: dict[str, Any], folder: Path, target: Path, names: _Names, private: list[str], **links: Any) -> None:
    hide = lambda data, name: _convert(data, name, names.hide)
    write = lambda path, data: ((target / path).parent.mkdir(parents=True, exist_ok=True), (target / path).write_bytes(data))
    with tarfile.open(folder / "submission.tar.gz") as tar:
        for member in tar:
            path = Path("app", *Path(member.name).parts[1:])
            if not member.isfile() or ".git" in path.parts or ".." in path.parts:
                continue
            write(names.hide(path.as_posix().encode()).decode(), hide(tar.extractfile(member).read(), member.name))
            if member.mode & 0o100:
                (target / path).chmod(0o755)
    for file in [*(folder / f for f in FILES if f != "run.json"), *sorted((folder / "reviews").glob("reviewer-*.json")), *sorted((folder / "screenshots").glob("*.png"))]:
        write(file.relative_to(folder), hide(file.read_bytes(), file.name))
    write("run.json", names.hide(json.dumps({k: v for k, v in run.items() if k not in ("workspace", "as_committed", "error")}, indent=2, ensure_ascii=False).encode() + b"\n"))
    write("questions.md", names.hide(questions([json.loads(line) for line in (folder / "events.jsonl").read_text(encoding="utf-8").splitlines()]).encode()))
    logs = {f: clean_log((folder / f).read_bytes(), private) for f in LOGS if f.startswith("events") and (folder / f).exists()}
    if text := transcript(folder, private):
        logs[TRANSCRIPT] = text
    for name, data in logs.items():
        write(name, gzip.compress(names.hide(data), mtime=0) if name == TRANSCRIPT else names.hide(data))
    picture = next((f"screenshots/{p.name}" for p in sorted((folder / "screenshots").glob("*.png")) if any((b.dir / "reference" / p.name).exists() for b in (benchmark, benchmark.continues) if b)), None)
    write("README.md", _readme(benchmark, run, _facts(benchmark, run, folder), picture, logs=list(logs), **links).encode())


def _check(folder: Path, private: list[str], links: list[str]) -> None:
    """Nothing may slip through: no model name, no key, and none of the words that the caller calls private. The addresses of the two repositories are public already."""
    words = re.compile(BLOB + rb"|(" + b"|".join(re.escape(w.encode()) for w in private) + rb")", re.I) if private else None
    for file in (p for p in folder.rglob("*") if p.is_file() and p.suffix != ".png"):
        data = gzip.decompress(file.read_bytes()) if file.suffix == ".gz" else file.read_bytes()
        for link in links if file == folder / "README.md" else []:
            data = data.replace(link.encode(), b"")
        try:
            data.decode("utf-8")
        except UnicodeDecodeError:
            continue
        found = next((m[1] for p in (TEXT, words) if p for m in p.finditer(data) if m[1]), None) or ((m := SECRET.search(data)) and m[0][:12])
        if found:
            raise BenchError(f"{file.relative_to(folder)} contains '{found.decode()}'. Nothing was committed for this run")


def _commit(repository: Path, folder: Path, branch: str, message: str) -> bool:
    """Commits a folder to a branch without touching the working tree. Returns False if nothing has changed."""
    with tempfile.TemporaryDirectory() as tmp:
        index = {"GIT_INDEX_FILE": f"{tmp}/index", "GIT_DIR": _git(repository, "rev-parse", "--absolute-git-dir"), "GIT_WORK_TREE": str(folder)}
        _git(folder, "add", "--all", "--force", ".", **index)
        tree = _git(folder, "write-tree", **index)
    parent = next((c for ref in (f"refs/heads/{branch}", f"refs/remotes/origin/{branch}") if (c := _git(repository, "for-each-ref", "--format=%(objectname)", ref))), None)
    if parent and _git(repository, "rev-parse", f"{parent}^{{tree}}") == tree:
        return False
    _git(repository, "update-ref", f"refs/heads/{branch}", _git(repository, "commit-tree", tree, *(["-p", parent] if parent else []), "-m", message))
    return True


def publish(repository: Path, names_file: Path, private: list[str], footer: str = "") -> list[str]:
    """Makes or updates the branch of every reviewed run, and the index in the working tree. Returns the branches that changed."""
    names = _Names({k: v for k, v in read_json(names_file).items()} if names_file.exists() else None)
    link = lambda folder: re.sub(r"\.git$", "", _git(folder, "remote", "get-url", "origin"))
    here, harness = link(repository), link(ROOT)
    changed, rows = [], defaultdict(list)
    for benchmark in (Benchmark.load(f.parent.name) for f in sorted(BENCHMARKS.glob("*/benchmark.json")) if f.parent.name != "smoke"):
        reasons = {e["run_id"]: e["reason"] for e in load_runs(benchmark)[1]}
        for folder in sorted(f.parent for f in (RESULTS / benchmark.id).glob("*/judgement.json")):
            run = read_json(folder / "run.json")
            branch, left_out = branch_of(run), reasons.get(run["run_id"])
            with tempfile.TemporaryDirectory() as tmp:
                _collect(benchmark, run, folder, Path(tmp), names, private, left_out=left_out, index=here, harness=harness)
                _check(Path(tmp), private, [here, harness])
                title = f"{run['candidate']['skill_name']} on {benchmark.id}, run of {run['started'][:10]}"
                if _commit(repository, Path(tmp), branch, f"{title}\n\n{footer}".strip()):
                    changed.append(branch)
            rows[benchmark.id].append({**_facts(benchmark, run, folder), "skill": run["candidate"]["skill_name"], "model": names.hide(run["candidate"]["requested_model"].encode()).decode().strip("@"), "id": run["run_id"][:15], "branch": branch, "note": left_out})
    write_json(names_file, names.table)
    (repository / "README.md").write_text(_index(rows, here, harness), encoding="utf-8")
    return changed


def _index(rows: dict[str, list[dict[str, Any]]], here: str, harness: str) -> str:
    lines = ["# Results of the AI skill benchmarks", "", f"Every run of [ai-skill-benchmarks]({harness}) has a branch of its own, with the code that the agent wrote, screenshots, questions and answers, reviews, scores and logs.", "",
             "Quality and efficiency are out of 100. Quality combines the scores of the blind reviewers. Efficiency combines time, interruptions, questions and cost. One run can be luck, so compare skills only over several runs.", ""]
    for benchmark_id, runs in rows.items():
        benchmark = Benchmark.load(benchmark_id)
        several = len({r["model"] for r in runs}) > 1
        lines += [f"## {benchmark.manifest['name']}", "", benchmark.manifest["summary"], ""]
        if several:
            lines += ["The runs used more than one model. A model has the same number everywhere: `model-1` here is `@@model-1@@` in the files of a run.", ""]
        lines += [f"| Skill | Run |{' Model |' if several else ''} Effort | Quality | Efficiency | Checks | Agent time | Cost |", f"| --- | --- |{' --- |' if several else ''} --- | ---: | ---: | ---: | ---: | ---: |"]
        noted = [r for r in runs if r["note"]]
        for r in sorted(runs, key=lambda r: (r["skill"], r["id"])):
            mark = f" <sup>{noted.index(r) + 1}</sup>" if r["note"] else ""
            lines.append(f"| {r['skill']} | [{r['id'][:4]}-{r['id'][4:6]}-{r['id'][6:8]} {r['id'][9:11]}:{r['id'][11:13]}]({here}/tree/{r['branch']}){mark} |{f" {r['model']} |" if several else ''} {r['effort']} | {r['quality']:.1f} | {r['efficiency']:.1f} | {r['checks']} | {r['agent']:.0f} min | ${r['cost']:.2f} |")
        lines += ["", *(f"<sup>{n}</sup> Not in the report. {r['note']}.  " for n, r in enumerate(noted, 1)), ""]
    lines += ["## Get one run", "", "```bash", f"git clone --single-branch --branch <branch> {here}", "```", "",
              "The applications were made for a test, so do not put them on the internet. Texts such as `@@model-1@@` stand for the names of models.", ""]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines))
