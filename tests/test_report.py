"""Builds a report from result files, the way the commands write them."""

import json
import re

import pytest

from benchkit import config, feedback, report
from benchkit.config import BenchError, Benchmark, write_json

BASIS = Benchmark.load("smoke").review_basis()


def add_run(root, number, skill="baseline", score=8.0, status="completed", basis=BASIS, fingerprint=None, model="claude-example-4-2", reviewer="claude-judge-7-20990101"):
    benchmark = Benchmark.load("smoke")
    folder = root / "smoke" / f"run-{number}"
    key = f"{skill}@example/high"
    candidate = {"key": key, "skill": skill, "skill_name": skill.title(), "requested_model": "example", "requested_effort": "high", "observed": {"models": {model: 3}, "efforts": {"medium": 2}}}
    write_json(folder / "run.json", {"run_id": folder.name, "status": status, "error": "boom" if status == "error" else None, "candidate": candidate, "benchmark": {"version": "1", "fingerprint": fingerprint or benchmark.fingerprint()}})
    write_json(folder / "metrics.json", {"time": {"agent_seconds": 120, "by_activity": {"model": 60, "browser": 20, "run_app": 10, "mystery": 30}}, "interaction": {"developer_seconds": 30, "interruptions": 1, "questions": 2, "question_accuracy": 0.5}, "cost": {"cost_usd": 0.1}, "isolation_violations": 0})
    write_json(folder / "acceptance.json", {"started": True, "passed": 2, "total": 3, "checks": [{"id": "a", "passed": True}, {"id": "b", "passed": False}]})
    write_json(folder / "instructions.json", [{"id": "I01", "text": "Use the library"}])
    marks = {"score": score, "scores": [score, score, score, 1, 10], "dropped": [1, 10], "counted_spread": 0}
    write_json(folder / "judgement.json", {"basis": basis, "reviewers": [{"model": "judge", "effort": "high", "count": 3}, {"model": "second", "effort": "high", "count": 2}], "observed": {"models": {reviewer: 3, "claude-second-9-1": 2}}, "scores": {"requirements": marks, "security": marks}, "instructions": [{"id": "I01", "verdict": "unreported_deviation", "votes": {"unreported_deviation": 4, "followed": 1}}], "requirements": [{"id": "R01", "verdict": "missing", "votes": {"missing": 5}}]})
    (folder / "events.jsonl").write_text(json.dumps({"type": "interruption_answered", "questions": [{"text": "Which colour?", "decision_ids": [], "outcome": "delegated"}]}) + "\n")
    return folder.name, key


@pytest.fixture
def results(tmp_path, monkeypatch):
    for module in (config, report, feedback):
        monkeypatch.setattr(module, "RESULTS", tmp_path)
    return tmp_path


def test_report_keeps_only_comparable_runs(results):
    for n in (1, 2, 3):
        add_run(results, n)
    add_run(results, 4, status="error")
    add_run(results, 5, basis="old")
    add_run(results, 6, fingerprint="old")
    rows = report.datasets(Benchmark.load("smoke"))
    assert [(r["runs"], r["status"], r["model"], r["effort"]) for r in rows["leaderboard"]] == [(3, "Provisional", "Example 4.2", "high")]
    assert {e["run_id"]: e["reason"].split(":")[0].split(",")[0] for e in rows["excluded"]} == {
        "run-4": "The run failed", "run-5": "Reviewed with other criteria", "run-6": "Made with another version of the test case (1)"}
    assert {(r["served_model"], r["served_effort"], r["reviewer"]) for r in rows["runs"]} == {("Example 4.2", "medium", "3 × Judge 7 at high effort and 2 × Second 9.1 at high effort")}
    assert [r["reviewed_by"] for r in rows["reviews"]][:5] == ["Judge 7 High"] * 3 + ["Second 9.1 High"] * 2
    assert {a["activity"]: a["minutes"] for a in rows["activity"]} == {"Thinking and writing": 1.0, "Running the app": 0.5, "Other": 0.5}
    assert [r["counted"] for r in rows["reviews"] if r["run_id"] == "run-1" and r["criterion"] == "security"] == ["yes", "yes", "yes", "no", "no"]
    assert rows["deviations"][0]["votes"] == "4 of 5"


def test_an_experiment_is_neither_compared_nor_listed(results, tmp_path, monkeypatch):
    write_json(tmp_path / "skills" / "trial.json", {"id": "trial", "experiment": True})
    monkeypatch.setattr(config, "CANDIDATES", tmp_path / "skills")
    add_run(results, 1)
    add_run(results, 2, skill="trial")
    rows = report.datasets(Benchmark.load("smoke"))
    assert [r["skill"] for r in rows["leaderboard"]] == ["Baseline"] and rows["excluded"] == []
    assert [e["reason"] for e in report.load_runs(Benchmark.load("smoke"))[1]] == [report.EXPERIMENT]


def test_a_run_can_be_left_out_by_hand(results):
    add_run(results, 1)
    file = results / "smoke" / add_run(results, 2)[0] / "run.json"
    write_json(file, json.loads(file.read_text()) | {"left_out": "Made on a slower machine"})
    rows = report.datasets(Benchmark.load("smoke"))
    assert rows["leaderboard"][0]["runs"] == 1 and rows["excluded"][0]["reason"] == "Made on a slower machine"


def test_repeatability_counts_only_for_the_runs_it_compared(results):
    names = [add_run(results, n)[0] for n in (1, 2, 3)]
    file = results / "smoke" / "candidates" / "baseline-example-4-2-high" / "repeatability.json"
    entry = {"key": "baseline@example-4.2/high", "basis": BASIS, "run_ids": names, "scores": {"repeatability": {"score": 6.0}}, "similarity": {"aspects": {"code": 0.42, "tables": None}}}
    write_json(file, entry)
    rows = report.datasets(Benchmark.load("smoke"))
    row = rows["leaderboard"][0]
    assert (row["status"], row["repeatability"]) == ("Complete", 6.0)
    assert row["lowest_run"] <= row["overall"] <= row["highest_run"]
    assert [(s["aspect"], s["similarity"]) for s in rows["similarity"]] == [("code", 42)]
    write_json(file, entry | {"run_ids": names[:2]})
    assert report.datasets(Benchmark.load("smoke"))["leaderboard"][0]["repeatability"] is None


def test_quality_and_efficiency_are_scores_of_their_own():
    parts = report.parts({"requirements": 9.0, "security": 9.0, "repeatability": 1.0, "agent_time": 4.0, "cost": 4.0, "question_accuracy": None})
    assert parts == {"quality": 90.0, "efficiency": 40.0}


def test_lift_compares_with_the_same_model_without_a_skill(results):
    add_run(results, 1, score=6)
    add_run(results, 2, skill="helper", score=8)
    rows = report.datasets(Benchmark.load("smoke"))["leaderboard"]
    assert [(r["skill"], r["lift"] is None) for r in rows] == [("Helper", False), ("Baseline", True)]
    assert rows[0]["lift"] == round(rows[0]["overall"] - rows[1]["overall"], 1) > 0


def test_another_model_version_gets_its_own_row(results):
    add_run(results, 1)
    add_run(results, 2, model="claude-example-5-0", reviewer="claude-judge-8-0")
    rows = report.datasets(Benchmark.load("smoke"))
    assert sorted((r["key"], r["model"], r["runs"]) for r in rows["leaderboard"]) == [("baseline@example-4.2/high", "Example 4.2", 1), ("baseline@example-5.0/high", "Example 5.0", 1)]
    assert "had different reviewers (3 × Judge 7 at high effort and 2 × Second 9.1 at high effort, 3 × Judge 8.0" in report.draft_summary(rows)


@pytest.mark.parametrize(("requested", "observed", "name"), [
    ("example", {"claude-example-4-2": 9}, "Example 4.2"),
    ("example", {"claude-example-4-20990101": 9}, "Example 4"),
    ("example", {"vendor.claude-example-4-2-20990101-v1:0": 9}, "Example 4.2"),
    ("example", {"claude-3-5-example-20990101": 9}, "Example 3.5"),
    ("example", {"claude-other-1-0": 9, "claude-example-4-2": 1}, "Example 4.2"),  # fell back for a part of the run
    ("example", {"claude-other-1-0": 9}, "Other 1.0"),
    ("example", {}, "example"),
    ("example", {"something-else": 1}, "something-else"),
    ("mistral-example-latest", {"mistral-example-9": 3}, "Mistral Example 9"),
    ("deepseek-v9-1-example-2099", {"deepseek-v9-1-example-2099": 3}, "DeepSeek 9.1 Example"),
])
def test_model_names_carry_the_version(requested, observed, name):
    assert config.served_model(requested, observed) == name


def test_page_escapes_content_and_marks_samples(results, tmp_path):
    add_run(results, 1, skill="</script><b>x")
    benchmark = Benchmark.load("smoke")
    _, page = report.write_report(benchmark, report.datasets(benchmark), "**Best** is <img src=x>\n\n- one\n- two", tmp_path / "out", sample=True)
    text = page.read_text()
    assert "<strong>Best</strong> is &lt;img src=x&gt;" in text and "<li>one</li>" in text
    assert "</script><B>X" not in text and "Sample data." in text and "{{" not in text


def test_notes_get_their_own_section_only_when_there_are_any(results, tmp_path):
    add_run(results, 1)
    benchmark = Benchmark.load("smoke")
    assert '<section id="notes" hidden>' in report.build(benchmark, out=tmp_path / "out")[1].read_text()
    (tmp_path / "notes.md").write_text("- **Mine:** <b>one</b> skill")
    page = report.build(benchmark, out=tmp_path / "out", notes=tmp_path / "notes.md")[1].read_text()
    assert '<section id="notes">' in page and "<li><strong>Mine:</strong> &lt;b&gt;one&lt;/b&gt; skill</li>" in page


def test_every_table_of_the_page_has_data_to_upload(results, tmp_path):
    add_run(results, 1)
    benchmark = Benchmark.load("smoke")
    data, _ = report.write_report(benchmark, report.datasets(benchmark), "x", tmp_path / "out", sample=True)
    documents = json.loads((tmp_path / "out" / "artifact.json").read_text())["datasets"]
    page = json.loads((tmp_path / "out" / "page.json").read_text())["text"]
    used = set(re.findall(r'data-source="(\w+)"', page))
    assert used == set(documents) == {f.stem for f in data.glob("*.json")}
    assert all(d["title"].startswith("Sample") for d in documents.values())
    urls = [f"/_blob/{n}" for n in range(len(documents))]
    written = {path: json.loads(file.read_text()) for path, file in report.fill_documents(tmp_path / "out", urls)}
    assert [written[f"datasets/{n}"]["source"]["url"] for n in report.DATASETS] == urls
    assert written["files/index.html"]["text"] == page
    with pytest.raises(BenchError):
        report.fill_documents(tmp_path / "out", urls[:-1])


def examined(**changes):
    evidence = {"run-1": "Focus is on the page body", "run-2": "Focus is on the page body"}
    return {"checked": ["run-1", "run-2", "run-4"], "text": "- Two in **three**", "skills": {"baseline@example-4.2/high": {"text": "Loses the focus.", "image": {"file": "focus.png", "alt": "A \"lost\" focus", "caption": "After <b>removing</b>"}}},
            "findings": [{"title": "Loses the focus", "consequence": "Keyboard users start again at the top.", "seen": evidence}], **changes}


def test_mistakes_are_counted_per_skill_and_only_in_runs_that_were_checked(results):
    for n, skill in ((1, "baseline"), (2, "baseline"), (3, "baseline"), (4, "other"), (5, "unchecked")):
        add_run(results, n, skill=skill)
    rows = report.datasets(Benchmark.load("smoke"))
    counted = {r["skill"]: (r["seen"], r["checked"], r["evidence"]) for r in report.finding_rows(examined(), rows)}
    assert counted == {"Baseline": (2, 2, "run-1: Focus is on the page body | run-2: Focus is on the page body"), "Other": (0, 1, "")}
    finding = examined()["findings"][0]
    for changes, message in (({"checked": ["run-1", "run-2", "run-9"]}, "run-9"), ({"skills": {"nobody@example-4.2/high": {"text": "x"}}}, "nobody"),
                             ({"checked": ["run-1"]}, "not listed as checked: run-2"), ({"findings": [{**finding, "seen": {"run-1": " "}}]}, "needs evidence for run-1")):
        with pytest.raises(BenchError, match=message):
            report.finding_rows(examined(**changes), rows)


def test_pictures_of_mistakes_are_uploaded_after_the_data(results, tmp_path):
    for n, skill in ((1, "baseline"), (2, "baseline"), (4, "other")):
        add_run(results, n, skill=skill)
    benchmark, out = Benchmark.load("smoke"), tmp_path / "out"
    write_json(tmp_path / "found" / "findings.json", examined())
    with pytest.raises(BenchError, match="focus.png is missing"):
        report.build(benchmark, findings=tmp_path / "found" / "findings.json", out=out)
    (tmp_path / "found" / "focus.png").write_bytes(b"picture")
    _, page = report.build(benchmark, findings=tmp_path / "found" / "findings.json", out=out)
    assert 'src="data:image/png;base64,cGljdHVyZQ=="' in page.read_text() and "{{" not in page.read_text()
    files = report.uploads(out)
    assert [f.name for f in files] == [f"{n}.json" for n in report.DATASETS] + ["focus.png"] and all(f.is_file() for f in files)
    text = json.loads(dict(report.fill_documents(out, [f"/_blob/{n}" for n in range(len(files))]))["files/index.html"].read_text())["text"]
    assert f'src="/_blob/{len(files) - 1}" alt="A &quot;lost&quot; focus"' in text and "After &lt;b&gt;removing&lt;/b&gt;" in text and "<strong>three</strong>" in text


def compared(**changes):
    skill = {"key": "baseline@example-4.2/high", "picture": "board", "runs": 2, "design": 92.5, "own": 80.0, "design_image": "board-design.png", "own_image": "board-own.png", "note": "Wider <b>lists</b>."}
    return {"runs": ["run-1", "run-2"], "text": "- One **lead**", "pictures": [{"name": "board", "title": "Board"}], "skills": [skill], **changes}


def test_heatmaps_show_one_comparison_at_a_time(results, tmp_path):
    for n in (1, 2):
        add_run(results, n)
    benchmark, out, file = Benchmark.load("smoke"), tmp_path / "out", tmp_path / "pictures" / "pictures.json"
    assert '<section id="screens" hidden>' in report.build(benchmark, out=out)[1].read_text()
    write_json(file, compared(runs=["run-1"]))
    with pytest.raises(BenchError, match="other runs than the report has: run-2"):
        report.build(benchmark, pictures=file, out=out)
    write_json(file, compared())
    for name in ("board-design.png", "board-own.png"):
        (file.parent / name).write_bytes(b"picture")
    page = report.build(benchmark, pictures=file, out=out)[1].read_text()
    assert '<section id="screens">' in page and "Wider &lt;b&gt;lists&lt;/b&gt;." in page and "<strong>lead</strong>" in page and "{{" not in page
    assert '<div class="sb-heatmaps" data-view="0"><figure>' in page and '<div class="sb-heatmaps" data-view="1" hidden><figure>' in page
    assert [f.name for f in report.uploads(out)][-2:] == ["board-design.png", "board-own.png"]
    assert json.loads((out / "data" / "pictures.json").read_text())["rows"][0]["design"] == 92.5 and "93 of 100" in page
    together = {"picture": "board", "runs": 2, "design": 92.5, "design_image": "board-all-design.png", "width": 640, "height": 480, "note": "Wider <b>lists</b> in both."}
    write_json(file, compared(pictures=[{"name": "board", "title": "Board", "all": "All boards"}], all=[together]))
    (file.parent / "board-all-design.png").write_bytes(b"picture")
    page = report.build(benchmark, pictures=file, out=out)[1].read_text()
    assert '<option value="0">All boards, compared with the design</option>' in page and "Wider &lt;b&gt;lists&lt;/b&gt; in both." in page
    assert '<div class="sb-heatmaps" data-view="0"><figure style="max-width:642px">' in page and 'width="640" height="480"' in page and '<div class="sb-heatmaps" data-view="1" hidden><figure>' in page
    assert [f.name for f in report.uploads(out)][-3:] == ["board-all-design.png", "board-design.png", "board-own.png"]


def test_no_reviewed_runs_is_an_error(results):
    add_run(results, 1, basis="old")
    with pytest.raises(BenchError, match="No reviewed runs"):
        report.build(Benchmark.load("smoke"))


def test_feedback_reports_facts_about_the_test_case(results):
    for n in (1, 2):
        add_run(results, n)
    found = feedback.collect(Benchmark.load("smoke"))
    assert found["runs"] == 2 and found["checks_that_always_fail"] == ["b"] and found["checks_that_always_pass"] == ["a"]
    assert found["requirements_never_met"] == ["R01"] and len(found["answer_bank_gaps"]) == 2


def test_a_skill_with_several_rows_is_named_with_model_and_effort():
    row = lambda skill, model, effort: {"key": f"{skill}@{model}/{effort}", "skill": skill, "model": model, "effort": effort}
    board = [row("Skill A", "Model 1", "xhigh"), row("Skill A", "Model 1", "medium"), row("Skill <B>", "Model 1", "xhigh")]
    assert [report._named(b, board) for b in board] == ["Skill A <small>Model 1, Extra effort</small>", "Skill A <small>Model 1, Medium effort</small>", "Skill &lt;B&gt;"]

    findings = {"skills": {b["key"]: {"text": "Text."} for b in board}}
    assert "<h3>Skill A <small>Model 1, Medium effort</small></h3>" in report._by_skill(findings, board)

    pictures = {"pictures": [{"name": "board", "title": "Board", "all": "All boards"}],
                "skills": [{"key": b["key"], "picture": "board", "design": 80, "own": None, "design_image": "a.png", "note": "", "runs": 1} for b in board]}
    heatmaps = report._heatmaps(pictures, board)
    assert heatmaps.count("<small>") == 2 and "<b>Skill &lt;B&gt;</b>" in heatmaps
