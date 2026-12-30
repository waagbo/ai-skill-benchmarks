"""Collects the results of a benchmark into datasets and fills the report page with them."""

from __future__ import annotations

import base64
import html
import json
import re
import shutil
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import RESULTS, SKILLS, BenchError, Benchmark, criteria, identified, is_experiment, model_name, read_json, scoring_config, served_model, write_json
from .judge import reviewers_of
from .scoring import leaderboard, measured_scores, overall

EFFORT = {"xhigh": "Extra"}  # the name that people see in the app

ASSETS = SKILLS / "benchmark-report" / "assets"
EXPECTED_RUNS = 3
MEASURED = {"agent_time": "Agent time", "developer_time": "Developer time", "interruptions": "Interruptions", "question_accuracy": "Question accuracy", "cost": "Cost"}
# Every table of the report, with the title and the description that readers of the data artifact see.
DATASETS = {
    "leaderboard": ("Leaderboard", "Total, quality, efficiency and score per criterion for every combination of skill, model and effort."),
    "measured": ("Time, questions and cost", "Averages per run, measured by the harness."),
    "activity": ("Agent time by activity", "Average minutes per run and activity, from the event log."),
    "reviews": ("Individual reviews", "Every score from every blind reviewer, and whether it counted."),
    "requirements": ("Unmet requirements", "Requirements that most reviewers judged partial or missing."),
    "deviations": ("Deviations from instructions", "Explicit instructions that most reviewers judged not followed."),
    "findings": ("Common and repeated mistakes", "What was checked in the code and in the running application of every run, and in how many runs of each skill it was found."),
    "pictures": ("Closeness of the screens", "How much of the content of a screenshot is also in the reference design, and in the other runs of the same skill, out of 100."),
    "similarity": ("Similarity between runs", "Measured overlap between repeated runs, in percent."),
    "runs": ("Runs", "Every run with its total, acceptance checks, and the model and effort that served it."),
    "excluded": ("Runs left out", "Runs that are not comparable, with the reason."),
}
# Eight groups at most, in a fixed order, so that a colour always means the same activity.
ACTIVITY_GROUPS = {
    "model": "Thinking and writing", "edit": "Editing files", "build": "Building", "test": "Testing", "run_app": "Running the app", "browser": "Running the app",
    "explore": "Reading code", "install": "Packages and database", "database": "Packages and database",
}


EXPERIMENT = "An experiment, not part of the comparison"


def group_dir(benchmark_id: str, key: str) -> Path:
    return RESULTS / benchmark_id / "candidates" / re.sub(r"[^a-z0-9]+", "-", key.lower()).strip("-")


def load_runs(benchmark: Benchmark) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    """The comparable runs, and the others with the reason why they are left out."""
    curves = benchmark.manifest["curves"]
    runs, excluded = [], []
    for file in sorted((RESULTS / benchmark.id).glob("*/run.json")):
        folder, run = file.parent, read_json(file)
        run["candidate"] = identified(run["candidate"])
        reason = None
        if run["benchmark"]["fingerprint"] != benchmark.fingerprint():
            reason = f"Made with another version of the test case ({run['benchmark']['version']})"
        elif run["status"] == "error":
            reason = f"The run failed: {run['error']}"
        elif run.get("left_out"):  # written by hand, for example for a run on a slower machine
            reason = run["left_out"]
        elif is_experiment(run["candidate"]["skill"]):
            reason = EXPERIMENT
        elif not (folder / "judgement.json").exists():
            reason = "Not reviewed yet"
        else:
            judged = read_json(folder / "judgement.json")
            if judged.get("basis") != benchmark.review_basis():
                reason = "Reviewed with other criteria, checks or reviewer settings, or not by every reviewer yet"
        if reason:
            excluded.append({"run_id": run["run_id"], "candidate": run["candidate"]["key"], "reason": reason})
            continue
        metrics = read_json(folder / "metrics.json")
        scores: dict[str, float | None] = {k: s["score"] for k, s in judged["scores"].items()}
        scores |= measured_scores(metrics, curves)
        i = metrics["interaction"]
        runs.append({
            **run, "folder": folder, "metrics": metrics, "judgement": judged, "scores": scores,
            "raw": {"agent_minutes": metrics["time"]["agent_seconds"] / 60, "developer_minutes": i["developer_seconds"] / 60, "interruptions": i["interruptions"], "questions": i["questions"], "contradictions": i.get("contradictions", 0),
                    "question_accuracy": None if i["question_accuracy"] is None else i["question_accuracy"] * 100, "cost_usd": metrics["cost"]["cost_usd"]},
        })
    return runs, excluded


def datasets(benchmark: Benchmark) -> dict[str, list[dict[str, Any]]]:
    runs, excluded = load_runs(benchmark)
    if not runs:
        raise BenchError("No reviewed runs to report. " + "; ".join(f"{e['run_id']}: {e['reason']}" for e in excluded))
    repeat = {r["key"]: r for f in (RESULTS / benchmark.id / "candidates").glob("*/repeatability.json") if _covers(r := read_json(f), runs, benchmark.review_basis())}
    board = leaderboard(runs, {k: r["scores"]["repeatability"] for k, r in repeat.items()}, scoring_config()["weights"], EXPECTED_RUNS)
    by_config = {(b["candidate"]["skill"], b["candidate"]["model"], b["candidate"]["requested_effort"]): b for b in board}

    rows: dict[str, list[dict[str, Any]]] = {n: [] for n in DATASETS}
    rows["excluded"] = [e for e in excluded if e["reason"] != EXPERIMENT]
    for b in board:
        c = b["candidate"]
        members = [r for r in runs if r["candidate"]["key"] == b["key"]]
        base = by_config.get(("baseline", c["model"], c["requested_effort"]))
        identity = {"key": b["key"], "skill": c["skill_name"], "model": c["model"], "effort": c["requested_effort"] or "default"}
        rows["leaderboard"].append({**identity, "rank": b["rank"], "overall": b["overall"], **parts(b["scores"]), "lowest_run": min(b["run_totals"].values()), "highest_run": max(b["run_totals"].values()), "runs": b["runs"],
                                    "status": "Provisional" if b["provisional"] else "Complete",
                                    "lift": round(b["overall"] - base["overall"], 1) if base and base is not b else None, **{n: b["scores"].get(n) for n in scoring_config()["weights"]}})
        rows["measured"].append({**identity, **{k: None if v is None else round(v, 2) for k, v in b["raw"].items()}})
        minutes: Counter[str] = Counter()
        for r in members:
            for activity, seconds in r["metrics"]["time"]["by_activity"].items():
                minutes[ACTIVITY_GROUPS.get(activity, "Other")] += seconds / 60 / len(members)
        rows["activity"] += [{**identity, "activity": a, "minutes": round(minutes[a], 2)} for a in dict.fromkeys([*ACTIVITY_GROUPS.values(), "Other"]) if minutes[a]]
        if b["key"] in repeat:
            rows["similarity"] += [{**identity, "aspect": a.replace("_", " "), "similarity": round(v * 100)} for a, v in repeat[b["key"]]["similarity"]["aspects"].items() if v is not None]
        for r in members:
            acceptance = read_json(r["folder"] / "acceptance.json")
            observed = r["candidate"]["observed"]
            rows["runs"].append({**identity, "run_id": r["run_id"], "overall": b["run_totals"][r["run_id"]], "ended": r["status"].replace("_", " "), "checks_passed": acceptance["passed"], "checks": acceptance["total"],
                                 "served_model": ", ".join(map(model_name, observed["models"])), "served_effort": ", ".join(observed["efforts"]) or "not reported", "reviewer": _reviewer(r["judgement"])})
            for name, s in r["judgement"]["scores"].items():
                dropped, by = Counter(s["dropped"]), [f"{_name(g, r['judgement'])} {EFFORT.get(g['effort'], g['effort'].title())}" for g in reviewers_of(r["judgement"]) for _ in range(g["count"])]
                for n, value in enumerate(s["scores"], 1):
                    counted = dropped[value] == 0
                    dropped[value] -= not counted
                    rows["reviews"].append({**identity, "run_id": r["run_id"], "criterion": name, "reviewer": n, "reviewed_by": by[n - 1], "score": value, "counted": "yes" if counted else "no"})
            texts = {i["id"]: i["text"] for i in read_json(r["folder"] / "instructions.json")}
            rows["deviations"] += [{**identity, "run_id": r["run_id"], "instruction": texts.get(i["id"], i["id"]), "verdict": "Not reported by the agent" if i["verdict"] == "unreported_deviation" else "Reported by the agent",
                                    "votes": f"{i['votes'][i['verdict']]} of {sum(i['votes'].values())}"} for i in r["judgement"]["instructions"] if i["verdict"] != "followed"]
            wanted = {q["id"]: q["text"] for q in benchmark.requirements()}
            rows["requirements"] += [{**identity, "run_id": r["run_id"], "requirement": wanted[q["id"]], "verdict": q["verdict"]} for q in r["judgement"]["requirements"] if q["id"] in wanted and q["verdict"] != "met"]
    return rows


def parts(scores: dict[str, float | None]) -> dict[str, float | None]:
    """How good the result is and what it took, each out of 100. A skill can be strong in one and weak in the other. Repeatability is in neither."""
    part = lambda names: overall({n: scores.get(n) for n in names}, scoring_config()["weights"])
    return {"quality": part([n for n in scores if n not in MEASURED and n != "repeatability"]), "efficiency": part(MEASURED)}


def _reviewer(judged: dict[str, Any]) -> str:
    *others, last = [f"{g['count']} × {_name(g, judged)} at {g['effort']} effort" for g in reviewers_of(judged)]
    return f"{', '.join(others)} and {last}" if others else last


def _name(group: dict[str, Any], judged: dict[str, Any]) -> str:
    return served_model(group["model"], judged["observed"]["models"])


def _covers(repeatability: dict[str, Any], runs: list[dict[str, Any]], basis: str) -> bool:
    """A repeatability score is valid only for exactly the runs that it compared."""
    return repeatability.get("basis") == basis and set(repeatability["run_ids"]) == {r["run_id"] for r in runs if r["candidate"]["key"] == repeatability["key"]}


def finding_rows(findings: dict[str, Any], rows: dict[str, list[dict[str, Any]]]) -> list[dict[str, Any]]:
    """Counts in how many runs of each skill a mistake was found. A mistake is repeated only if the count says so, not because someone remembers it that way.

    'checked' lists the runs that were examined for every finding, so that a run nobody looked at does not pass for one without mistakes."""
    skill_of = {r["run_id"]: r["key"] for r in rows["runs"]}
    checked, counted = set(findings["checked"]), []
    if unknown := checked - set(skill_of):
        raise BenchError(f"The findings name runs that are not in the report: {', '.join(sorted(unknown))}")
    if unknown := set(findings.get("skills", {})) - set(skill_of.values()):
        raise BenchError(f"The findings name skills that are not in the report: {', '.join(sorted(unknown))}. It has: {', '.join(sorted(set(skill_of.values())))}")
    for f in findings["findings"]:
        if strange := set(f["seen"]) - checked:
            raise BenchError(f"'{f['title']}' was found in runs that are not listed as checked: {', '.join(sorted(strange))}")
        if empty := [r for r, evidence in f["seen"].items() if not evidence.strip()]:
            raise BenchError(f"'{f['title']}' needs evidence for {', '.join(empty)}")
        for b in rows["leaderboard"]:
            looked = [r for r in checked if skill_of[r] == b["key"]]
            seen = sorted(r for r in looked if r in f["seen"])
            if looked:
                counted.append({"finding": f["title"], "consequence": f["consequence"], **{k: b[k] for k in ("key", "skill", "model", "effort")}, "seen": len(seen), "checked": len(looked), "evidence": " | ".join(f"{r}: {f['seen'][r]}" for r in seen)})
    return counted


def _named(row: dict[str, Any], board: list[dict[str, Any]]) -> str:
    """The skill as HTML, with the model and the effort only where they tell two rows of the same skill apart."""
    several = len({b["key"] for b in board if b["skill"] == row["skill"]}) > 1
    return html.escape(row["skill"], quote=False) + (f' <small>{html.escape(row["model"])}, {EFFORT.get(row["effort"], row["effort"].title())} effort</small>' if several else "")


def _by_skill(findings: dict[str, Any], board: list[dict[str, Any]]) -> str:
    """What to expect from each skill, in the order of the leaderboard."""
    parts = []
    for b in board:
        if not (entry := findings.get("skills", {}).get(b["key"])):
            continue
        image = entry.get("image")
        figure = f'<figure><img src="{{{{IMAGE:{image["file"]}}}}}" alt="{html.escape(image["alt"])}" loading="lazy"><figcaption>{html.escape(image["caption"], quote=False)}</figcaption></figure>' if image else ""
        parts.append(f'<article><h3>{_named(b, board)}</h3>{markdown(entry["text"])}{figure}</article>')
    return f'<div class="sb-skills">{"".join(parts)}</div>' if parts else ""


def _images(findings: dict[str, Any]) -> list[str]:
    return list(dict.fromkeys(e["image"]["file"] for e in findings.get("skills", {}).values() if e.get("image")))


def picture_rows(pictures: dict[str, Any], rows: dict[str, list[dict[str, Any]]]) -> list[dict[str, Any]]:
    """The measured closeness of the screens. It must cover exactly the runs of the report, or the averages would mean something else."""
    if pictures["skills"] and set(pictures["runs"]) != (wanted := {r["run_id"] for r in rows["runs"]}):
        raise BenchError(f"The pictures were compared for other runs than the report has: {', '.join(sorted(set(pictures['runs']) ^ wanted))}. Run bench pictures again")
    return [{**{k: b[k] for k in ("key", "skill", "model", "effort")}, "picture": p["title"], "runs": s["runs"], "design": s["design"], "own": s["own"]}
            for b in rows["leaderboard"] for p in pictures["pictures"] for s in pictures["skills"] if (s["key"], s["picture"]) == (b["key"], p["name"])]


def _heatmaps(pictures: dict[str, Any], board: list[dict[str, Any]]) -> str:
    """One group of heatmaps for every screen and comparison, first those with all runs in one picture. The page shows one group at a time."""
    views, groups = [], []

    def view(title: str, figures: str) -> None:
        groups.append(f'<div class="sb-heatmaps" data-view="{len(views)}"{" hidden" if views else ""}>{figures}</div>')
        views.append(f'<option value="{len(views)}">{html.escape(title, quote=False)}</option>')

    for p in pictures["pictures"]:
        for s in (s for s in pictures.get("all", []) if s["picture"] == p["name"]):
            view(f"{p['all']}, compared with the design",
                 f'<figure style="max-width:{s["width"] + 2}px"><figcaption><strong>All {s["runs"]} runs<span>{int(s["design"] + 0.5)} of 100</span></strong>{html.escape(s["note"], quote=False)}</figcaption>'
                 f'<img src="{{{{IMAGE:{s["design_image"]}}}}}" width="{s["width"]}" height="{s["height"]}" alt="{html.escape(p["title"])} of the design, with red where the runs differ from it" loading="lazy"></figure>')
    for against, compared in (("design", "compared with the design"), ("own", "compared with the skill’s other runs")):
        for p in pictures["pictures"]:
            shown = [(b, s) for b in board for s in pictures["skills"] if (s["key"], s["picture"]) == (b["key"], p["name"]) and s[against] is not None]
            if not shown:
                continue
            figures = "".join(
                f'<figure><figcaption><strong><b>{_named(b, board)}</b><span>{int(s[against] + 0.5)} of 100</span></strong>'
                + (f'{html.escape(s["note"], quote=False)} ' if against == "design" and s["note"] else "") + ("One run only." if s["runs"] == 1 else "")
                + f'</figcaption><img src="{{{{IMAGE:{s[f"{against}_image"]}}}}}" alt="{html.escape(p["title"])} of {html.escape(b["skill"])}, with red where it differs" loading="lazy"></figure>' for b, s in shown)
            view(f"{p['title']}, {compared}", figures)
    return f'<p><select class="dash-select" id="heatmap-view" aria-label="Heatmaps">{"".join(views)}</select></p>{"".join(groups)}' if views else ""


def draft_summary(rows: dict[str, list[dict[str, Any]]]) -> str:
    """Used until someone writes a summary. States only what follows directly from the numbers."""
    board = rows["leaderboard"]
    first = board[0]
    name = lambda r: f"{r['skill']} with {r['model']} at {r['effort']} effort"
    parts = [f"**{name(first)} {'leads with' if len(board) > 1 else 'scored'} {first['overall']} of 100.**"]
    if len(board) > 1:
        gap = round(first["overall"] - board[1]["overall"], 1)
        overlap = board[1]["highest_run"] >= first["lowest_run"]
        parts.append(f"{name(board[1])} follows {gap} points behind." + (" Their individual runs overlap, so the order of these two is not settled." if overlap else ""))
    if any(r["status"] == "Provisional" for r in board):
        parts.append(f"Rows marked provisional have fewer than {EXPECTED_RUNS} runs or no repeatability score.")
    if len(reviewers := {r["reviewer"] for r in rows["runs"]}) > 1:
        parts.append(f"The runs had different reviewers ({', '.join(sorted(reviewers))}), so their scores are not fully comparable.")
    if n := sum(d["verdict"].startswith("Not") for d in rows["deviations"]):
        parts.append(f"Reviewers found {n} deviation{'s' if n > 1 else ''} from explicit instructions that the agent did not report.")
    return "\n\n".join(parts)


def markdown(text: str) -> str:
    """The few constructs a summary needs: paragraphs, bullet lists, bold and code."""
    blocks = []
    for block in re.split(r"\n\s*\n", text.strip()):
        inline = lambda s: re.sub(r"`([^`]+)`", r"<code>\1</code>", re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", html.escape(s.strip(), quote=False)))
        lines = block.splitlines()
        if all(re.match(r"\s*[-*] ", line) for line in lines):
            blocks.append("<ul>" + "".join(f"<li>{inline(re.sub(r'^\s*[-*] ', '', line))}</li>" for line in lines) + "</ul>")
        else:
            blocks.append(f"<p>{inline(' '.join(lines))}</p>")
    return "\n".join(blocks)


def build(benchmark: Benchmark, summary: Path | None = None, findings: Path | None = None, pictures: Path | None = None, out: Path | None = None, notes: Path | None = None) -> tuple[Path, Path]:
    rows = datasets(benchmark)
    text = summary.read_text(encoding="utf-8") if summary else draft_summary(rows)
    return write_report(benchmark, rows, text, out or RESULTS / benchmark.id / "report", findings=read_json(findings) if findings else None,
                        pictures=read_json(pictures) if pictures else None, images=[p.parent for p in (findings, pictures) if p],
                        notes=notes.read_text(encoding="utf-8") if notes else "")


def write_report(benchmark: Benchmark, rows: dict[str, list[dict[str, Any]]], summary: str, out: Path, sample: bool = False,
                 findings: dict[str, Any] | None = None, pictures: dict[str, Any] | None = None, images: list[Path] = (), notes: str = "") -> tuple[Path, Path]:
    """'findings', 'pictures' and 'notes' are described in the benchmark-report skill. 'images' are the folders that their pictures are in."""
    findings = findings or {"checked": [], "findings": [], "text": "Nobody has looked for common and repeated mistakes in these runs yet."}
    pictures = pictures or {"runs": [], "text": "", "pictures": [], "skills": []}
    rows = {**rows, "findings": finding_rows(findings, rows), "pictures": picture_rows(pictures, rows)}
    heatmaps = _heatmaps(pictures, rows["leaderboard"])
    files = _images(findings) + re.findall(r"\{\{IMAGE:([^}]+)\}\}", heatmaps)
    for name in files:
        if not (source := next((f / name for f in images if (f / name).is_file()), None)):
            raise BenchError(f"The picture {name} is missing in {', '.join(map(str, images)) or 'the report, which got no folder with pictures'}")
        (out / "images" / name).parent.mkdir(parents=True, exist_ok=True)
        if source.resolve() != (out / "images" / name).resolve():
            shutil.copyfile(source, out / "images" / name)
    weights = scoring_config()["weights"]
    names = {c["id"]: c["name"] for c in criteria(benchmark)["criteria"]} | MEASURED
    curves = benchmark.manifest["curves"]
    values = {
        "TITLE": f"{benchmark.manifest['name']}: skill benchmark",
        "BENCHMARK": html.escape(f"{benchmark.manifest['summary']} Test case version {benchmark.version}."),
        "SAMPLE": '<p class="sb-sample">Sample data. The skills and all numbers on this page are invented to show the layout.</p>' if sample else "",
        "SUMMARY": markdown(summary),
        "NOTES": markdown(notes) if notes.strip() else "",
        "NO_NOTES": "" if notes.strip() else " hidden",
        "FINDINGS": markdown(findings["text"]) + _by_skill(findings, rows["leaderboard"]),
        "PICTURES": markdown(pictures["text"]) if pictures["text"].strip() else "",
        "HEATMAPS": heatmaps,
        "NO_PICTURES": "" if heatmaps else " hidden",
        "REVIEWER": " or ".join(sorted({r["reviewer"] for r in rows["runs"]})),
        "WEIGHTS": "".join(f"<li>{names[k]} {v:g}%</li>" for k, v in weights.items() if k in names),
        "CURVES": "".join(f"<li>{names[k]}: 10 at {curves[k]['target']:g} {u} or less, 1 at {curves[k]['ceiling']:g} {u} or more</li>" for k, u in {"agent_time": "minutes", "developer_time": "minutes", "interruptions": "interruptions", "cost": "US dollars"}.items()),
        "DATE": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
    }
    page = _fill((ASSETS / "page.html").read_text(encoding="utf-8"), values)
    for name, data in rows.items():
        write_json(out / "data" / f"{name}.json", {"rows": data, "meta": [{"label": "Made by", "value": "bench report"}, {"label": "Input", "value": f"results/{benchmark.id}"}]})
    # The documents of the data artifact. Only the address of each uploaded file and the time are still open.
    label = "Sample: " if sample else ""
    write_json(out / "artifact.json", {
        "title": values["TITLE"],
        "datasets": {n: {"title": label + title, "description": text, "source": {"kind": "file", "url": "", "name": f"{n}.json", "format": "json"}, "fixed": True} for n, (title, text) in DATASETS.items()},
        "images": files,
    })
    write_json(out / "page.json", {"text": page})
    embedded = json.dumps(rows, ensure_ascii=False).replace("<", "\\u003c")
    page = _with_images(page, {n: f"data:image/{Path(n).suffix[1:]};base64,{base64.b64encode((out / 'images' / n).read_bytes()).decode()}" for n in files})
    (out / "report.html").write_text(_fill((ASSETS / "standalone.html").read_text(encoding="utf-8"), {"TITLE": values["TITLE"], "PAGE": page, "DATA": embedded}), encoding="utf-8")
    return out / "data", out / "report.html"


def uploads(folder: Path) -> list[Path]:
    """The files that the data artifact needs, in a fixed order: the data first, then the pictures."""
    return [*(folder / "data" / f"{n}.json" for n in DATASETS), *(folder / "images" / n for n in read_json(folder / "artifact.json")["images"])]


def _with_images(page: str, addresses: dict[str, str]) -> str:
    return re.sub(r"\{\{IMAGE:([^}]+)\}\}", lambda m: addresses[m[1]], page)


def fill_documents(folder: Path, urls: list[str]) -> list[tuple[str, Path]]:
    """Writes one file per document of the data artifact. Returns the path in the artifact and the file.

    'urls' are the addresses of the uploaded files in the order of uploads()."""
    artifact = read_json(folder / "artifact.json")
    if len(urls) != (wanted := len(uploads(folder))) or not all(u.startswith("/_blob/") for u in urls):
        raise BenchError(f"Expected {wanted} addresses that start with /_blob/")
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    documents = {"dash/meta": {"title": artifact["title"]}}
    for (name, document), url in zip(artifact["datasets"].items(), urls):
        documents[f"datasets/{name}"] = {**document, "source": {**document["source"], "url": url}, "updated": {"at": now, "by": "Claude"}}
    page = read_json(folder / "page.json")["text"]
    documents["files/index.html"] = {"text": _with_images(page, dict(zip(artifact["images"], urls[len(DATASETS):])))}
    written = []
    for path, document in documents.items():
        file = folder / "documents" / f"{path.replace('/', '-').removesuffix('.html')}.json"
        write_json(file, document)
        written.append((path, file))
    return written


def _fill(template: str, values: dict[str, str]) -> str:
    return re.sub(r"\{\{(\w+)\}\}", lambda m: values[m[1]], template)
