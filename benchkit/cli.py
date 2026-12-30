"""Command line of the harness. The skills in .claude/skills call these commands."""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import fcntl
import json
import shutil
import signal
import subprocess
import sys
import tempfile
from itertools import product
from pathlib import Path
from typing import Any, Iterator

from .config import BENCHMARKS, CANDIDATES, RESULTS, BenchError, Benchmark, Candidate, criteria, finished_runs, harness_config, identified, model_name, panel_config, read_json, scoring_config, started_from, submission, write_json

DEFAULT_RUNS = 3
LOCK = Path(tempfile.gettempdir()) / "bench.lock"


def run_dirs(benchmark: Benchmark, selection: list[str]) -> list[Path]:
    """The selected runs. Without a selection: every run of the current test case that did not fail technically."""
    folder = RESULTS / benchmark.id
    if selection:
        chosen = [folder / s for s in selection]
        if missing := [str(c) for c in chosen if not (c / "run.json").exists()]:
            raise BenchError("No such run: " + ", ".join(missing))
        return chosen
    runs = [(p.parent, read_json(p)) for p in sorted(folder.glob("*/run.json"))]
    return [f for f, r in runs if r["status"] != "error" and r["benchmark"]["fingerprint"] == benchmark.fingerprint()]


@contextlib.contextmanager
def alone() -> Iterator[None]:
    """Runs and evaluations use the same port and remove the database containers that appeared meanwhile, so only one at a time.

    The lock is for the whole machine, because another copy of this repository uses the same port and the same Docker."""
    with LOCK.open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as e:
            raise BenchError("Another run or evaluation is in progress. Wait until it is finished.") from e
        yield


def need_docker(benchmark: Benchmark) -> None:
    """Without it no application with a database starts, which would look like a fault of the application."""
    if "docker" in benchmark.manifest["acceptance"].get("requires", []) and subprocess.run(["docker", "info"], capture_output=True).returncode:
        raise BenchError("Docker does not answer. Start it first: the applications need it for their database.")


def cmd_doctor(_args: argparse.Namespace) -> None:
    from .analyze import ENV
    probes = {
        "claude": ["claude", "--version"], "node": ["node", "--version"], "git": ["git", "--version"], "dotnet": ["dotnet", "--version"],
        "docker": ["docker", "info", "--format", "{{.ServerVersion}}"], "semgrep": ["semgrep", "--version"], "lizard": ["lizard", "--version"],
        "playwright": ["node", "-e", "console.log(require('playwright/package.json').version)"],
    }
    failed = False
    for name, command in probes.items():
        try:
            result = subprocess.run(command, env=ENV, capture_output=True, text=True, timeout=30)
            ok, text = result.returncode == 0, (result.stdout.strip() or result.stderr.strip()).splitlines()[:1]
        except FileNotFoundError:
            ok, text = False, ["not found"]
        except subprocess.TimeoutExpired:
            ok, text = False, ["does not answer"]
        failed |= not ok
        print(f"{'ok  ' if ok else 'MISS'} {name:11} {''.join(text)}")
    if failed:
        raise BenchError("Something is missing. See README.md, Requirements.")


def cmd_list(_args: argparse.Namespace) -> None:
    for file in sorted(BENCHMARKS.glob("*/benchmark.json")):
        b = read_json(file)
        print(f"benchmark  {b['id']:20} {b['version']}  {b['name']}")
    for file in sorted(CANDIDATES.glob("*.json")):
        c = read_json(file)
        print(f"skill      {c['id']:20} {c['name']}")


def cmd_run(args: argparse.Namespace) -> None:
    from .driver import Run, new_run_id  # needs the Agent SDK, which the other commands do not
    benchmark = Benchmark.load(args.benchmark)
    candidates = [Candidate.load(s, m, e) for s, m, e in product(args.skill, args.model, args.effort)]
    limit = benchmark.manifest["limits"]
    total = len(candidates) * args.runs
    print(f"{benchmark.id} {benchmark.version}: {total} runs, one after the other")
    for c in candidates:
        print(f"  {c.key}  x{args.runs}")
    print(f"Upper limit: {total * limit['agent_minutes']} minutes of agent time and ${total * limit['budget_usd']} for the runs, plus the reviews.")
    starts = {c.key: finished_runs(benchmark, c) for c in candidates} if benchmark.continues else {}
    if args.dry_run:
        return
    need_docker(benchmark)
    # Rounds, not blocks: if something disturbs the machine or the service, it does not hit one candidate only.
    for number in range(args.runs):
        for c in candidates:
            print(f"\n[{number + 1}/{args.runs}] {c.key}", flush=True)
            with alone():
                run = Run(benchmark, c, new_run_id(c), starts[c.key][number % len(starts[c.key])] if starts else None)
                record = asyncio.run(run.execute())
            for record in [*run.snapshots, record]:
                _print_run(benchmark, record)


def _print_run(benchmark: Benchmark, record: dict[str, Any]) -> None:
    m = read_json(RESULTS / benchmark.id / record["run_id"] / "metrics.json")
    print(f"  {record['status']}{': ' + record['error'] if record['error'] else ''}  {record['run_id']}" + (f", taken from {record['taken_from']}" if "taken_from" in record else ""))
    print(f"  agent {m['time']['agent_seconds'] / 60:.1f} min, developer {m['interaction']['developer_seconds'] / 60:.1f} min, "
          f"{m['interaction']['interruptions']} interruptions, {m['interaction']['questions']} questions, {m['interaction']['contradictions']} contradictions, ${m['cost']['cost_usd']}, "
          f"served by {', '.join(map(model_name, m['observed']['models']))} at {', '.join(m['observed']['efforts']) or 'unknown'} effort", flush=True)


def cmd_evaluate(args: argparse.Namespace) -> None:
    from .accept import accept
    from .analyze import analyze
    from .instructions import check_instructions
    benchmark = Benchmark.load(args.benchmark)
    need_docker(benchmark)
    for folder in run_dirs(benchmark, args.run):
        if (folder / "acceptance.json").exists() and not args.force:
            continue
        run = read_json(folder / "run.json")
        workspace = submission(folder)
        print(f"{run['run_id']}", flush=True)
        analysis = benchmark.manifest["analysis"]
        report = analyze(workspace, analysis["baseline_advisories"], analysis["profile"], benchmark.manifest["acceptance"].get("build"), benchmark.manifest["workspace_files"])
        write_json(folder / "static-analysis.json", report)
        write_json(folder / "instructions.json", check_instructions(workspace, benchmark.instructions()))
        with tempfile.TemporaryDirectory(prefix="bench-evaluate-") as tmp:
            with alone():
                result = accept(benchmark, workspace, Path(tmp), started_from(benchmark, run))
            shutil.rmtree(folder / "screenshots", ignore_errors=True)
            for image in Path(tmp).glob("*.png"):
                (folder / "screenshots").mkdir(exist_ok=True)
                shutil.move(image, folder / "screenshots" / image.name)
            write_json(folder / "acceptance.json", result)
        s = report["summary"]
        print(f"  build {'ok' if report['build']['succeeded'] else 'FAILED'}, {result['passed']} of {result['total']} checks passed, "
              f"{s['security_findings']} security and {s['quality_findings']} quality findings in {s['code_lines']} lines", flush=True)


def cmd_judge(args: argparse.Namespace) -> None:
    from .blind import bundle_run
    from .judge import judgement, panel, reusable
    benchmark = Benchmark.load(args.benchmark)
    basis = benchmark.review_basis()
    for folder in run_dirs(benchmark, args.run):
        if not args.force and _is_current(folder / "judgement.json", basis):
            continue
        if not (folder / "acceptance.json").exists():
            raise BenchError(f"Evaluate {folder.name} first: bench evaluate -b {benchmark.id} {folder.name}")
        ident, bundle = bundle_run(benchmark, folder)
        print(f"{folder.name} is reviewed as {ident}", flush=True)
        kept = [] if args.force or not (folder / "judgement.json").exists() else reusable(read_json(folder / "judgement.json"), [read_json(f) for f in sorted((folder / "reviews").glob("reviewer-*.json"))], benchmark)
        reviews = asyncio.run(panel(bundle, "run", panel_config(benchmark), criteria(benchmark), kept))
        for r in reviews:
            write_json(folder / "reviews" / f"reviewer-{r['reviewer']}.json", r)
        facts = {"build_failed": not read_json(folder / "static-analysis.json")["build"]["succeeded"], "app_did_not_start": not read_json(folder / "acceptance.json")["started"]}
        result = judgement(reviews, "run", criteria(benchmark), facts)
        write_json(folder / "judgement.json", {"basis": benchmark.review_basis(result["reviewers"]), **result})
        _print_panel(benchmark, reviews, sum(r in kept for r in reviews))
        _print_scores(result)


def cmd_repeatability(args: argparse.Namespace) -> None:
    from .blind import bundle_candidate
    from .judge import judgement, panel, reusable
    from .report import group_dir
    from .similarity import compare
    benchmark = Benchmark.load(args.benchmark)
    basis = benchmark.review_basis()
    groups: dict[str, list[Path]] = {}
    for folder in run_dirs(benchmark, []):
        if (folder / "acceptance.json").exists():
            groups.setdefault(identified(read_json(folder / "run.json")["candidate"])["key"], []).append(folder)
    for key, folders in groups.items():
        target = group_dir(benchmark.id, key) / "repeatability.json"
        ids = [f.name for f in folders]
        if len(folders) < 2:
            print(f"{key}: only one run, no repeatability score")
            continue
        before = read_json(target) if target.exists() and not args.force else {}
        same_runs = before.get("run_ids") == ids
        if same_runs and before["basis"] == basis:
            continue
        similarity = compare(
            [submission(f) for f in folders],
            [{c["id"]: c["passed"] for c in read_json(f / "acceptance.json")["checks"]} for f in folders],
            [_decisions(f) for f in folders])
        ident, bundle = bundle_candidate(benchmark, folders, similarity)
        print(f"{key}: {len(folders)} runs are compared as {ident}", flush=True)
        kept = reusable(before, before["reviews"] + before.get("paused_reviews", []), benchmark) if same_runs else []
        reviews = asyncio.run(panel(bundle, "candidate", panel_config(benchmark), criteria(benchmark), kept))
        result = judgement(reviews, "candidate", criteria(benchmark))
        write_json(target, {"key": key, "basis": benchmark.review_basis(result["reviewers"]), "run_ids": ids, "similarity": similarity, **result, "reviews": reviews, "paused_reviews": [r for r in kept if r not in reviews]})
        _print_panel(benchmark, reviews, sum(r in kept for r in reviews))
        _print_scores(result)


def _print_panel(benchmark: Benchmark, reviews: list[dict[str, Any]], kept: int) -> None:
    from .judge import missing_seats, served_by_others
    print(f"  {len(reviews)} reviews, {kept} of them from before", *served_by_others(reviews), sep="\n  ", flush=True)
    if missing := missing_seats(panel_config(benchmark), reviews):
        print(f"  {len(missing)} more are made in another environment: bench export-reviews", flush=True)


def _is_current(result: Path, basis: str) -> bool:
    return result.exists() and read_json(result).get("basis") == basis


def _decisions(folder: Path) -> set[str]:
    events = [json.loads(line) for line in (folder / "events.jsonl").read_text(encoding="utf-8").splitlines()]
    return {d for e in events if e["type"] == "interruption_answered" for q in e["questions"] for d in q["decision_ids"]}


def _print_scores(result: dict[str, Any]) -> None:
    for name, s in result["scores"].items():
        print(f"  {name:14} {s['score']:5}  from {s['scores']}" + (f", capped: {s['capped_by']}" if "capped_by" in s else ""), flush=True)


def cmd_report(args: argparse.Namespace) -> None:
    from .report import build, uploads
    benchmark = Benchmark.load(args.benchmark)
    _, page = build(benchmark, args.summary, args.findings, args.pictures, notes=args.notes)
    print(f"Page: {page}\nFiles to upload, in the order for the data artifact:")
    for file in uploads(page.parent):
        print(f"  {file}")


def cmd_pictures(args: argparse.Namespace) -> None:
    try:
        from .pictures import make
    except ImportError as e:
        raise BenchError("This needs two more packages. Start it with: uv run --group pictures bench pictures") from e
    from .report import load_runs
    benchmark = Benchmark.load(args.benchmark)
    out = RESULTS / benchmark.id / "pictures"
    result = make(benchmark, load_runs(benchmark)[0], out)
    for s in result["skills"]:
        print(f"{s['picture']:12} {s['key']:55} like the design {s['design']:5}  like its own runs {s['own'] if s['own'] is not None else '-':>5}" + ("" if s["note"] else "  no note yet"))
    print(f"Write the text and the notes in {out / 'pictures.json'}")


def cmd_documents(args: argparse.Namespace) -> None:
    from .report import fill_documents
    folder = RESULTS / args.benchmark / "report"
    for path, file in fill_documents(folder, args.url):
        print(f"{path}  {file}")


def cmd_feedback(args: argparse.Namespace) -> None:
    from .feedback import collect
    benchmark = Benchmark.load(args.benchmark)
    result = collect(benchmark)
    write_json(benchmark.dir / "feedback" / f"{benchmark.version}.json", result)
    print(json.dumps(result, indent=2, ensure_ascii=False))


def cmd_calibrate(_args: argparse.Namespace) -> None:
    from .analyze import calibrate
    for result in calibrate():
        print("| Case | " + " | ".join(result["tools"]) + " |\n| --- |" + " --- |" * len(result["tools"]))
        for name, hits in result["rows"].items():
            print(f"| {name} | " + " | ".join(hits.get(t, "") for t in result["tools"]) + " |")
        print()


def cmd_check(_args: argparse.Namespace) -> None:
    """Consistency of the configuration, without running anything."""
    problems = []
    weights = scoring_config()["weights"]
    if abs(sum(weights.values()) - 100) > 1e-9:
        problems.append(f"The weights sum to {sum(weights.values())}, not 100")
    if missing := {c["id"] for c in criteria()["criteria"]} - weights.keys():
        problems.append(f"Criteria without a weight: {sorted(missing)}")
    if sum(r["count"] for r in panel_config()) < 3:
        problems.append("Olympic scoring needs at least three reviewers")
    if (paused := [bool(r.get("paused")) for r in harness_config()["reviewers"]]) != sorted(paused):
        problems.append("Paused reviewers must come last. Otherwise the others get their numbers, and overwrite their reviews")
    for file in sorted(CANDIDATES.glob("*.json")):
        Candidate.load(file.stem, "any", None)
    for file in sorted(BENCHMARKS.glob("*/benchmark.json")):
        b = Benchmark.load(file.parent.name)
        b.fingerprint()
        decisions = {d["id"] for d in b.answers()["decisions"]}
        for r in b.requirements():
            if "decision" in r and r["decision"] not in decisions:
                problems.append(f"{b.id}: {r['id']} refers to the unknown decision {r['decision']}")
        verified = {r.get("decision") for r in b.requirements()}
        problems += [f"{b.id}: deliberate gap {d['id']} is never verified" for d in b.answers()["decisions"] if d.get("deliberate_gap") and d["id"] not in verified]
        problems += [f"{b.id}: the picture {p['name']} has no reference/{p['name']}.png" for p in b.manifest.get("pictures", []) if not (b.dir / "reference" / f"{p['name']}.png").exists()]
        problems += [f"{b.id}: no curve for {m}" for m in ("agent_time", "developer_time", "interruptions", "cost") if m not in b.manifest["curves"]]
    if problems:
        raise BenchError("\n".join(problems))
    print("Configuration is consistent")


def cmd_pack(args: argparse.Namespace) -> None:
    from .transfer import pack
    benchmark = Benchmark.load(args.benchmark)
    if args.folder.exists():
        raise BenchError(f"{args.folder} exists already")
    write_json(args.names, pack(run_dirs(benchmark, args.run), args.folder / benchmark.id, args.transcripts, args.private))
    print(f"Packed into {args.folder}. The model names are in {args.names}. Keep that file out of the repository.")


def cmd_unpack(args: argparse.Namespace) -> None:
    from .transfer import unpack
    benchmark = Benchmark.load(args.benchmark)
    for folder in unpack(args.folder / benchmark.id, read_json(args.names), RESULTS / benchmark.id):
        print(folder.name)


def cmd_publish(args: argparse.Namespace) -> None:
    from .publish import publish
    changed = publish(args.repository.resolve(), args.names, args.private, args.footer.read_text(encoding="utf-8") if args.footer else "")
    print("\n".join(changed) or "Every run is there already")
    print(f"The index is in {args.repository / 'README.md'}. Look at it, commit it, and push it with the branches above.")


def cmd_export_reviews(args: argparse.Namespace) -> None:
    from .packages import export
    benchmark = Benchmark.load(args.benchmark)
    folders = [f for f in run_dirs(benchmark, args.run) if (f / "judgement.json").exists()]
    print(f"{len(export(benchmark, folders, args.folder, args.private))} packages in {args.folder}")


def cmd_make_reviews(args: argparse.Namespace) -> None:
    from .packages import make
    for file in make(args.folder):
        r = read_json(file)
        print(f"{file.parent.name} reviewer {r['reviewer']}: {r['seconds']} s, ${r['cost_usd']:.2f}, {r['observed']['models']}, " + ", ".join(f"{k} {s['score']}" for k, s in r["scores"].items()), flush=True)


def cmd_import_reviews(args: argparse.Namespace) -> None:
    from .packages import collect
    benchmark = Benchmark.load(args.benchmark)
    print(f"{len(collect(benchmark, args.folder))} reviews added. Count them with bench judge and bench repeatability.")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="bench", description="Benchmark AI coding skills")
    commands = parser.add_subparsers(dest="command", required=True)

    def add(name: str, handler: Any, help: str, benchmark: bool = True, runs: bool = False) -> argparse.ArgumentParser:
        p = commands.add_parser(name, help=help)
        p.set_defaults(handler=handler)
        if benchmark:
            p.add_argument("-b", "--benchmark", required=True)
        if runs:
            p.add_argument("run", nargs="*", help="run ids (default: every run that is not done yet)")
        if runs or name == "repeatability":
            p.add_argument("--force", action="store_true", help="do it again, even if a result exists")
        return p

    add("doctor", cmd_doctor, "check that the required programs are installed", benchmark=False)
    add("check", cmd_check, "check that the configuration is consistent", benchmark=False)
    add("list", cmd_list, "list benchmarks and skills", benchmark=False)
    run = add("run", cmd_run, "run skills against a benchmark")
    run.add_argument("-s", "--skill", nargs="+", required=True, help="ids from candidates/")
    run.add_argument("-m", "--model", nargs="+", required=True)
    run.add_argument("-e", "--effort", nargs="+", default=[None], help="low, medium, high, xhigh or max (default: the default of the model)")
    run.add_argument("-n", "--runs", type=int, default=DEFAULT_RUNS, help=f"runs per skill, model and effort (default: {DEFAULT_RUNS})")
    run.add_argument("--dry-run", action="store_true", help="only show what would run")
    add("evaluate", cmd_evaluate, "build, analyse and test the submissions", runs=True)
    add("judge", cmd_judge, "blind reviews of each run, with Olympic scoring", runs=True)
    add("repeatability", cmd_repeatability, "rate how similar repeated runs are")
    add("pictures", cmd_pictures, "measure how close the screens are to the design and to each other, and draw heatmaps")
    page = add("report", cmd_report, "create the leaderboard and the report page")
    page.add_argument("--summary", type=Path, help="Markdown file with the executive summary")
    page.add_argument("--findings", type=Path, help="JSON file with the common and repeated mistakes. Its pictures are in the same folder")
    page.add_argument("--pictures", type=Path, help="the pictures.json that bench pictures wrote")
    page.add_argument("--notes", type=Path, help="Markdown file with what readers should know before they trust the ranking")
    add("documents", cmd_documents, "prepare the documents of the data artifact").add_argument("url", nargs="+", help="addresses of the uploaded files, in the order in which bench report lists them")
    for name, handler, help in (("pack", cmd_pack, "copy results without the names of the models, to move them to another machine through the repository"),
                                ("unpack", cmd_unpack, "add packed results from another machine")):
        p = add(name, handler, help, runs=name == "pack")
        p.add_argument("--folder", type=Path, required=True, help="where the packed results are")
        if name == "pack":
            p.add_argument("--transcripts", action="store_true", help="only the transcripts, cleaned, to add them to results that were moved before")
            p.add_argument("--private", nargs="*", default=[], help="words to remove from the transcripts, such as your name")
        p.add_argument("--names", type=Path, required=True, help="JSON file with the names of the models. It never goes into the repository")
    p = add("publish", cmd_publish, "one branch per reviewed run in a repository of their own, with an index", benchmark=False)
    p.add_argument("--repository", type=Path, required=True, help="a clone of the repository for results")
    p.add_argument("--names", type=Path, required=True, help="JSON file with the names of the models. Use the same file every time, and keep it out of both repositories")
    p.add_argument("--private", nargs="*", default=[], help="words that must not be published, such as your name")
    p.add_argument("--footer", type=Path, help="text file with the last lines of every commit message")
    export = add("export-reviews", cmd_export_reviews, "blinded packages for reviewers of another service, for an environment that has its key", runs=True)
    export.add_argument("--private", nargs="*", default=[], help="words that must not be in a package, such as your name")
    make = add("make-reviews", cmd_make_reviews, "make the reviews in the packages, in the environment that has the key", benchmark=False)
    collect = add("import-reviews", cmd_import_reviews, "add the finished reviews to the results")
    for p in (export, make, collect):
        p.add_argument("--folder", type=Path, required=True, help="where the packages are")
    add("feedback", cmd_feedback, "find weaknesses in the test case itself")
    add("calibrate", cmd_calibrate, "measure what the analyzers detect", benchmark=False)

    args = parser.parse_args(argv)
    # Without this, a stopped harness would leave the application and its database running.
    signal.signal(signal.SIGINT, signal.default_int_handler)  # a shell ignores it for programs in the background
    signal.signal(signal.SIGTERM, lambda *_: signal.raise_signal(signal.SIGINT))  # asyncio knows how to end a run on this one
    try:
        args.handler(args)
    except BenchError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0
