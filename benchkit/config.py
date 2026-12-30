"""Paths, configuration files and content hashes."""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
import tarfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
BENCHMARKS = ROOT / "benchmarks"
CANDIDATES = ROOT / "candidates"
CONFIG = ROOT / "config"
RESULTS = ROOT / "results"
SKILLS = ROOT / ".claude" / "skills"
WORK = ROOT / ".work"
CACHE = ROOT / ".cache"

# One message can hold several images. The default of the Agent SDK, 1 MB, is too small for a single reference image.
MAX_MESSAGE_BYTES = 100 * 1024 * 1024
EFFORTS = ("low", "medium", "high", "xhigh", "max")


class BenchError(RuntimeError):
    """A problem the operator has to fix. Shown without a traceback."""


def read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as e:
        raise BenchError(f"Missing file: {path}") from e
    except json.JSONDecodeError as e:
        raise BenchError(f"Invalid JSON in {path}: {e}") from e


def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def archive(workspace: Path, folder: Path, as_committed: bool = False) -> None:
    """Keeps the source code with the results, because the workspace is a temporary folder.

    The second archive also has the history, the git hooks and the files of the agent. A follow-up task goes on from there.
    With 'as_committed', the first one leaves out what .gitignore leaves out, such as the output of a build in a folder of any name."""
    built = {"bin", "obj", "node_modules"}
    ignored: set[str] = set()
    if as_committed:
        listed = subprocess.run(["git", "ls-files", "-z", "--others", "--ignored", "--exclude-standard", "--directory"], cwd=workspace, check=True, capture_output=True, text=True).stdout
        ignored = {f"app/{name.rstrip('/')}" for name in listed.split("\0") if name}
    for name, skip, left_out in (("submission", built | {".git"}, ignored), ("workspace", built, set())):
        with tarfile.open(folder / f"{name}.tar.gz", "w:gz") as target:
            target.add(workspace, "app", filter=lambda f: None if skip & set(Path(f.name).parts) or f.name in left_out else f)


def finished_runs(benchmark: "Benchmark", candidate: "Candidate") -> list[Path]:
    """The runs of the first task that a follow-up of this candidate can go on from, oldest first."""
    first = Benchmark.load(benchmark.manifest["continues"])
    runs = [(p.parent, read_json(p)) for p in sorted((RESULTS / first.id).glob("*/run.json"))]
    found = [f for f, r in runs if r["status"] == "completed" and r["benchmark"]["fingerprint"] == first.fingerprint()
             and r["candidate"]["key"] == candidate.key and (f / "workspace.tar.gz").exists()]
    if not found:
        raise BenchError(f"{candidate.key} has no finished run of {first.id} to go on from. Run that first.")
    return found


def submission(folder: Path) -> Path:
    """The submission of a run: its workspace, or the archived copy if the workspace is gone or has output of a build in it."""
    run, archive = read_json(folder / "run.json"), folder / "submission.tar.gz"
    workspace = Path(run["workspace"])
    if workspace.is_dir() and not run.get("as_committed"):
        return workspace
    if not archive.exists():
        raise BenchError(f"The submission of {folder.name} is gone: {workspace}")
    target = WORK / "restored" / folder.name
    if not target.exists():
        with tarfile.open(archive) as f:
            f.extractall(target, filter=_only_inside)
    return target / "app"


def _only_inside(member: tarfile.TarInfo, path: str) -> tarfile.TarInfo | None:
    """Leaves out links that point outside the submission, instead of giving up."""
    try:
        return tarfile.data_filter(member, path)
    except tarfile.FilterError:
        return None


def started_from(benchmark: "Benchmark", run: dict[str, Any]) -> Path | None:
    """The submission that a follow-up run went on from."""
    return submission(RESULTS / benchmark.manifest["continues"] / run["started_from"]) if "started_from" in run else None


def tree_hash(root: Path, include: list[str] | None = None) -> str:
    """Content hash of a folder (or of the listed entries in it), stable across machines."""
    digest = hashlib.sha256()
    files: list[Path] = []
    for entry in [root / i for i in include] if include else [root]:
        if entry.is_file():
            files.append(entry)
        elif entry.is_dir():
            files += [f for f in entry.rglob("*") if f.is_file() and ".git" not in f.parts]
        else:
            raise BenchError(f"Missing file: {entry}")
    for f in sorted(files):
        digest.update(f.relative_to(root).as_posix().encode() + b"\0" + f.read_bytes() + b"\0")
    return digest.hexdigest()[:16]


@dataclass(frozen=True)
class Benchmark:
    id: str
    dir: Path
    manifest: dict[str, Any]

    @classmethod
    def load(cls, benchmark_id: str) -> "Benchmark":
        folder = BENCHMARKS / benchmark_id
        manifest = read_json(folder / "benchmark.json")
        if manifest.get("id") != benchmark_id:
            raise BenchError(f"{folder}/benchmark.json has id {manifest.get('id')!r}, expected {benchmark_id!r}")
        return cls(benchmark_id, folder, manifest)

    @property
    def version(self) -> str:
        return self.manifest["version"]

    @property
    def continues(self) -> "Benchmark | None":
        """The test case whose finished applications this one goes on from."""
        return Benchmark.load(self.manifest["continues"]) if "continues" in self.manifest else None

    def fingerprint(self) -> str:
        """Hash of everything that can influence a run. Results with different fingerprints are not comparable."""
        entries = ["prompt.md", "answers.json", *self.manifest["workspace_files"]]
        own = tree_hash(self.dir, entries)
        return hashlib.sha256((own + first.fingerprint()).encode()).hexdigest()[:16] if (first := self.continues) else own

    def review_basis(self, reviewers: list[dict[str, Any]] | None = None) -> str:
        """Hash of everything that a review depends on besides the submission. Scores with different bases are not comparable.

        With 'reviewers', the basis that these would have had under the present criteria and checks."""
        groups = [[r["model"], r["effort"], r["count"]] for r in reviewers or panel_config(self)]
        settings = [*(groups[0] if len(groups) == 1 else groups), self.manifest.get("skip_criteria", [])]
        parts = [tree_hash(self.dir, ["requirements.json", "instructions.json", "acceptance"]), tree_hash(SKILLS / "benchmark-review"), json.dumps(settings)]
        return hashlib.sha256("\0".join(parts).encode()).hexdigest()[:16]

    def answers(self) -> dict[str, Any]:
        """In a follow-up, the product owner still has the earlier positions, except where the new ones replace them."""
        own = read_json(self.dir / "answers.json")
        if not (first := self.continues):
            return own
        earlier = first.answers()
        # What the first task left open on purpose is settled by now.
        known = [{k: v for k, v in d.items() if k != "deliberate_gap"} for d in earlier["decisions"]]
        return {**earlier, **own, "decisions": _merged(known, own["decisions"])}

    def instructions(self) -> list[dict[str, Any]]:
        own = read_json(self.dir / "instructions.json")["instructions"]
        return _merged(first.instructions(), own) if (first := self.continues) else own

    def documents(self) -> list[Path]:
        """What the agent got to read, the newest first."""
        return [*(self.dir / n for n in self.manifest["workspace_files"]), *(first.documents() if (first := self.continues) else [])]

    def requirements(self) -> list[dict[str, str]]:
        return read_json(self.dir / "requirements.json")["requirements"]


def _merged(first: list[dict[str, Any]], own: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Entries with an id. A new entry replaces the one with the same id."""
    return list({e["id"]: e for e in [*first, *own]}.values())


@dataclass(frozen=True)
class Step:
    """One command that the human types. Most skills have one. A workflow has several, some of them in a fresh session."""

    prompt: str
    command: str  # the prompt without the task, which is what the human has to type
    done: str  # tells the matcher when the step is over
    next_command: str | None
    approval: bool = False  # the human reads the documents that the closing message names, and approves them by going on
    report: bool = False  # the work is finished after this step, and its closing message is the report on it
    snapshot: str | None = None  # the state after this step is also recorded as a run of this candidate
    setup: bool = False  # comes before the task, so most of its questions are about the skill and not about the application
    planning: bool = False  # comes before the step that does the work. Then "go ahead" must not sound like the order to build everything
    repeat: str | None = None  # the human types the same command again, in a fresh session, for as long as this is true

    @property
    def last(self) -> bool:
        return self.next_command is None


@dataclass(frozen=True)
class Candidate:
    """What is being compared: a skill, driven by a model, at an effort level."""

    skill: dict[str, Any]
    model: str
    effort: str | None

    @classmethod
    def load(cls, skill_id: str, model: str, effort: str | None) -> "Candidate":
        if effort is not None and effort not in EFFORTS:
            raise BenchError(f"Unknown effort {effort!r}. Use one of: {', '.join(EFFORTS)}")
        skill = read_json(CANDIDATES / f"{skill_id}.json")
        if skill.get("id") != skill_id:
            raise BenchError(f"candidates/{skill_id}.json has id {skill.get('id')!r}")
        if "steps" in skill and (skill.get("prompt_prefix") or sum("{task}" in s["prompt"] for s in skill["steps"]) != 1):
            raise BenchError(f"candidates/{skill_id}.json: exactly one step contains {{task}}, and there is no prompt_prefix")
        if any(s.get("once") and "{task}" in s["prompt"] for s in skill.get("steps", [])):
            raise BenchError(f"candidates/{skill_id}.json: a follow-up needs the step with {{task}}, so it cannot be 'once'")
        for n, step in enumerate(skill.get("steps", []), 1):
            if "repeat" in step and not all(s.get("fresh_session") for s in skill["steps"][n - 1:n + 1]):
                raise BenchError(f"candidates/{skill_id}.json: step {n} is repeated in fresh sessions, so it and the step after it need fresh_session")
            if "snapshot" in step:
                other = read_json(CANDIDATES / f"{step['snapshot']}.json")
                same = lambda s: (s["prompt"], s.get("fresh_session", False))
                if other["source"] != skill["source"] or [same(s) for s in other["steps"]] != [same(s) for s in skill["steps"][:n]]:
                    raise BenchError(f"candidates/{skill_id}.json: step {n} is not where {step['snapshot']} ends")
        return cls(skill, model, effort)

    def sessions(self, task: str, follow_up: bool = False) -> list[list[Step]]:
        """The steps, grouped by the session they run in."""
        steps = self.skill.get("steps") or [{"prompt": self.skill.get("prompt_prefix", "") + "{task}"}]
        if follow_up:  # the starting point of each candidate has the state of its own first run already
            steps = [{k: v for k, v in s.items() if k != "snapshot"} for s in steps if not s.get("once")]
        commands = [s["prompt"].replace("{task}", "").strip() for s in steps]
        start = next(n for n, s in enumerate(steps) if "{task}" in s["prompt"])
        work = next((n for n, s in enumerate(steps) if s.get("report") or s.get("repeat")), len(steps) - 1)
        sessions: list[list[Step]] = []
        for n, s in enumerate(steps):
            if n == 0 or s.get("fresh_session"):
                sessions.append([])
            sessions[-1].append(Step(s["prompt"].replace("{task}", task), commands[n], s.get("done", "the agent reports that this step is complete"), commands[n + 1] if n + 1 < len(steps) else None,
                                     s.get("approval", False), s.get("report", False), s.get("snapshot"), n < start, n < work, s.get("repeat")))
        return sessions

    @property
    def key(self) -> str:
        return candidate_key(self.skill["id"], self.model, self.effort)


def is_experiment(skill_id: str) -> bool:
    """An experiment is run and rated like any other skill, and stays out of the comparison. The file decides, so that this can change after the run."""
    file = CANDIDATES / f"{skill_id}.json"
    return file.exists() and bool(read_json(file).get("experiment"))


def candidate_key(skill_id: str, model: str, effort: str | None) -> str:
    return f"{skill_id}@{model}/{effort or 'default'}"


def model_name(model: str) -> str:
    """The family and the version: 'claude-<family>-4-2-20990101' becomes '<Family> 4.2'. The same for the models of other reviewers. Anything else stays as it is."""
    if m := re.search(r"claude-(?P<family>[a-z]+)-(?P<major>\d+)(?:-(?P<minor>\d{1,2}))?(?!\d)", model) \
            or re.search(r"claude-(?P<major>\d+)(?:-(?P<minor>\d{1,2}))?-(?P<family>[a-z]+)", model):
        return f"{m['family'].title()} {m['major']}" + (f".{m['minor']}" if m["minor"] else "")
    if re.match(r"(mistral|deepseek)-", model):
        name = re.sub(r"-\d{4,}$|-latest$|\bv(?=\d)", "", model)
        return re.sub(r"(?<=\d)-(?=\d)", ".", name).replace("-", " ").title().replace("Deepseek", "DeepSeek")
    return model


def served_model(requested: str, observed: dict[str, int]) -> str:
    """The name, with its version, of the model that did the work. A short name such as an alias means another version over time.

    If a service fell back to another model for a part of the run, the requested one still names the run."""
    names = [m for m in observed if requested.lower().removesuffix("-latest") in m.lower()] or list(observed) or [requested]
    return model_name(names[0])


def identified(candidate: dict[str, Any]) -> dict[str, Any]:
    """A candidate from run.json, named after the model version that served it. Runs of different versions never share a row."""
    model = served_model(candidate["requested_model"], candidate["observed"]["models"])
    return {**candidate, "model": model, "key": candidate_key(candidate["skill"], model.lower().replace(" ", "-"), candidate["requested_effort"])}


def harness_config(benchmark: Benchmark | None = None) -> dict[str, Any]:
    """config/harness.json, with the overrides from benchmark.json if there are any."""
    config = read_json(CONFIG / "harness.json")
    for section, values in (benchmark.manifest.get("harness", {}) if benchmark else {}).items():
        config[section] = {**config[section], **values} if isinstance(values, dict) else values
    return config


def panel_config(benchmark: Benchmark | None = None) -> list[dict[str, Any]]:
    """The reviewers that count. The reviews of a paused one stay where they are, and count again when the pause is over."""
    return [r for r in harness_config(benchmark)["reviewers"] if not r.get("paused")]


def scoring_config() -> dict[str, Any]:
    return read_json(CONFIG / "scoring.json")


def criteria(benchmark: Benchmark | None = None) -> dict[str, Any]:
    """The review criteria, without those that do not apply to this benchmark (skip_criteria in benchmark.json)."""
    book = read_json(SKILLS / "benchmark-review" / "criteria.json")
    skipped = benchmark.manifest.get("skip_criteria", []) if benchmark else []
    return {**book, "criteria": [c for c in book["criteria"] if c["id"] not in skipped]}
