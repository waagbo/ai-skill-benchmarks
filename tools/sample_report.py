"""Shows what a report looks like before any money is spent:  uv run python tools/sample_report.py

All skills and numbers are invented. The page says so. The output goes to .work/, never to results/.
"""

import random

from benchkit.config import WORK, Benchmark, scoring_config
from benchkit.report import ACTIVITY_GROUPS, DATASETS, draft_summary, parts, write_report
from benchkit.scoring import curve, olympic, overall

SKILLS = {"No skill": 0.0, "Sample skill A": 1.3, "Sample skill B": 0.5}
LARGE, SMALL = "Model L 2.1", "Model S 2.1"
CONFIGS = [(LARGE, "high", 7.4), (SMALL, "high", 6.5), (SMALL, "medium", 6.0)]
CRITERIA = ("requirements", "design", "alignment", "security", "code_quality")
ASPECTS = ("projects", "packages", "files", "types", "endpoints", "tables", "columns", "components", "code", "behaviour")


def main() -> None:
    rng = random.Random(7)
    benchmark = Benchmark.load("csharp-task-board")
    curves, weights = benchmark.manifest["curves"], scoring_config()["weights"]
    rows = {n: [] for n in DATASETS}
    half = lambda v: max(1, min(10, round(v * 2) / 2))
    for model, effort, level in CONFIGS:
        for skill, lift in SKILLS.items():
            lift *= 1.4 if model == SMALL else 0.7
            key = f"{'baseline' if skill == 'No skill' else skill.lower().replace(' ', '-')}@{model.lower().replace(' ', '-')}/{effort}"
            identity = {"key": key, "skill": skill, "model": model, "effort": effort}
            count = 2 if (skill, model, effort) == ("Sample skill B", SMALL, "medium") else 3
            totals, reviewed = [], {c: [] for c in CRITERIA}
            repeatability = round(5 + lift + rng.uniform(-0.5, 1), 2) if count == 3 else None
            asks = {"No skill": 1, "Sample skill A": 9, "Sample skill B": 4}[skill]
            raw = {"agent_minutes": 26 + lift * 18 + rng.uniform(-4, 8), "developer_minutes": 3 + asks * 1.6, "interruptions": asks, "questions": asks + 2, "question_accuracy": rng.choice([50, 67, 75, 80]), "cost_usd": 5 + lift * 5 + level / 3}
            measured = {"agent_time": curve(raw["agent_minutes"], **_c(curves["agent_time"])), "developer_time": curve(raw["developer_minutes"], **_c(curves["developer_time"])),
                        "interruptions": curve(raw["interruptions"], **_c(curves["interruptions"])), "question_accuracy": round(1 + raw["question_accuracy"] / 100 * 9, 2), "cost": curve(raw["cost_usd"], **_c(curves["cost"]))}
            for n in range(1, count + 1):
                run_id = f"sample-{key.replace('@', '-').replace('/', '-')}-{n}"
                scores = {}
                for c in CRITERIA:
                    marks = [half(level + lift + rng.gauss(0, 0.8)) for _ in range(5)]
                    result = olympic(marks)
                    scores[c] = result["score"]
                    reviewed[c].append(result["score"])
                    dropped = list(result["dropped"])
                    for r, m in enumerate(marks, 1):
                        out = m in dropped
                        if out:
                            dropped.remove(m)
                        rows["reviews"].append({**identity, "run_id": run_id, "criterion": c, "reviewer": r, "reviewed_by": f"{LARGE} High", "score": m, "counted": "no" if out else "yes"})
                totals.append(overall({**scores, **measured, "repeatability": repeatability}, weights))
                rows["runs"].append({**identity, "run_id": run_id, "overall": totals[-1], "ended": "completed", "checks_passed": min(19, round(12 + scores["requirements"] * 0.7)), "checks": 19, "served_model": model, "served_effort": effort, "reviewer": f"5 × {LARGE} at high effort"})
            mean = {c: round(sum(v) / len(v), 2) for c, v in reviewed.items()}
            mean |= {"repeatability": repeatability, **measured}
            rows["leaderboard"].append({**identity, "overall": round(sum(totals) / len(totals), 1), "lowest_run": min(totals), "highest_run": max(totals), "runs": count, "status": "Complete" if count == 3 else "Provisional", **parts(mean), **mean})
            rows["measured"].append({**identity, **{k: round(v, 2) for k, v in raw.items()}})
            shares = {a: rng.uniform(0.5, 1.5) * w for a, w in zip(dict.fromkeys([*ACTIVITY_GROUPS.values(), "Other"]), (5, 1, 1.2, 0.8 + lift, 0.8, 0.6, 0.5, 0.4))}
            rows["activity"] += [{**identity, "activity": a, "minutes": round(raw["agent_minutes"] * s / sum(shares.values()), 2)} for a, s in shares.items()]
            rows["similarity"] += [{**identity, "aspect": a, "similarity": round(max(5, min(100, 45 + lift * 14 + rng.uniform(-25, 30) - (30 if a in ("code", "files") else 0))))} for a in ASPECTS]
    board = rows["leaderboard"]
    board.sort(key=lambda r: -r["overall"])
    base = {(r["model"], r["effort"]): r["overall"] for r in board if r["skill"] == "No skill"}
    for n, r in enumerate(board, 1):
        r |= {"rank": n, "lift": None if r["skill"] == "No skill" else round(r["overall"] - base[r["model"], r["effort"]], 1)}
    order = [r["key"] for r in board]
    for name in ("measured", "activity", "similarity", "runs"):
        rows[name].sort(key=lambda r: order.index(r["key"]))
    first = lambda skill, model: next(r for r in rows["runs"] if r["skill"] == skill and r["model"] == model)
    pick = lambda r: {k: r[k] for k in ("key", "skill", "model", "effort", "run_id")}
    rows["deviations"] = [{**pick(first("No skill", SMALL)), "instruction": "Every interactive element is a Fluent UI component if the library has one for it, and deviations are named in the final message", "verdict": "Not reported by the agent", "votes": "4 of 5"},
                          {**pick(first("Sample skill B", LARGE)), "instruction": "Tests are real: none skipped, empty or asserting a constant", "verdict": "Reported by the agent", "votes": "3 of 5"}]
    rows["requirements"] = [{**pick(r), "requirement": q, "verdict": "missing"} for q, skills in {"Removing a card archives it. Archived cards can be viewed and restored": ("No skill",), "A save based on outdated data is rejected with a message instead of overwriting the other change": ("No skill", "Sample skill B")}.items() for r in rows["runs"] if r["skill"] in skills]
    examined = [r for r in rows["runs"] if r["model"] == LARGE]
    seen = lambda evidence, *skills: {r["run_id"]: evidence for r in examined if (r["skill"], int(r["run_id"][-1])) in skills}
    every = [(s, n) for s in SKILLS for n in (1, 2, 3)]
    findings = {
        "checked": [r["run_id"] for r in examined],
        "text": "- **Most solutions lose the keyboard focus** after a card is removed, with and without a skill.\n- **Sample skill B repeats one mistake in all three runs:** a failed save shows only the general error bar.",
        "skills": {next(r["key"] for r in board if r["skill"] == s and r["model"] == LARGE): {"text": text} for s, text in {
            "No skill": "- Deletes cards for good without asking, in two of three runs.", "Sample skill A": "- No mistake of its own in more than one run.", "Sample skill B": "- Shows only the general error bar when a save fails, in every run."}.items()},
        "findings": [
            {"title": "Loses the keyboard focus after removing a card", "consequence": "Keyboard users start again at the top of the page.", "seen": seen("The focus is on the page body", *every[:-1])},
            {"title": "Shows only the general error bar when a save fails", "consequence": "The user does not learn whether the text was saved.", "seen": seen("Only the general error bar appears", *[e for e in every if e[0] == "Sample skill B"])},
            {"title": "Deletes cards for good without asking", "consequence": "The product owner wanted an archive.", "seen": seen("DELETE removes the row", ("No skill", 1), ("No skill", 3))}]}
    lift = {(r["skill"], r["model"], r["effort"]): r["lift"] for r in board}
    asked = {r["skill"]: r["questions"] for r in rows["measured"]}
    summary = f"""{draft_summary(rows)}

- Sample skill A changes the total by {lift['Sample skill A', SMALL, 'medium']:+} points with {SMALL} at medium effort, and by {lift['Sample skill A', LARGE, 'high']:+} with {LARGE} at high effort.
- Sample skill A asks {asked['Sample skill A']} questions per run. Without a skill, the agent asks {asked['No skill']}."""
    _, page = write_report(benchmark, rows, summary, WORK / "sample-report", sample=True, findings=findings)
    print(page)


def _c(c: dict) -> dict:
    return {"target": c["target"], "ceiling": c["ceiling"]}


if __name__ == "__main__":
    main()
