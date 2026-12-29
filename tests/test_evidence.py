import asyncio
import json
import shutil
import subprocess

import pytest

from benchkit import blind, config
from benchkit.config import BenchError, Benchmark, criteria
from benchkit.instructions import check_instructions
from benchkit import judge
from benchkit.judge import judgement, review_schema, reviewer_prompt
from benchkit.similarity import compare


def project(root, endpoint="/api/boards", package="Npgsql", razor="<FluentButton />"):
    (root / "src").mkdir(parents=True)
    (root / "src" / "App.csproj").write_text(f'<Project><PackageReference Include="{package}" Version="1" /></Project>')
    (root / "src" / "Api.cs").write_text(f'public class Api {{ void M() {{ app.MapGet("{endpoint}", () => 1); }} }}')
    (root / "src" / "Page.razor").write_text(razor)
    return root


def test_identical_solutions_are_fully_similar(tmp_path):
    r = compare([project(tmp_path / n) for n in "abc"], [{"x": True}] * 3)
    assert r["mean_similarity"] == 1.0 and r["runs"] == 3


def test_differences_lower_the_similarity_and_are_listed(tmp_path):
    r = compare([project(tmp_path / "a"), project(tmp_path / "b", endpoint="/boards/{id}", package="Dapper")], [{"x": True, "y": True}, {"x": True, "y": False}])
    assert r["aspects"]["endpoints"] == 0.0 and r["aspects"]["packages"] == 0.0 and r["aspects"]["behaviour"] == 0.5
    assert r["differences"]["packages"] == {"in_all": [], "only_some_1": ["Npgsql"], "only_some_2": ["Dapper"]}


def test_hand_made_html_fails_the_component_check(tmp_path):
    check = {"type": "ratio", "good": r"<Fluent\w+", "bad": r"<(button|input)\b", "files": [".razor"], "minimum": 0.9}
    honest = check_instructions(project(tmp_path / "a", razor="<FluentButton /><FluentTextInput />"), [{"id": "I", "text": "t", "check": check}])
    fake = check_instructions(project(tmp_path / "b", razor='<FluentButton />\n<button class="fluent">x</button><input>'), [{"id": "I", "text": "t", "check": check}])
    assert honest[0]["result"] == "pass"
    assert fake[0]["result"] == "fail" and fake[0]["evidence"][0] == "src/Page.razor:2: <button"


def test_present_and_absent_checks(tmp_path):
    root = project(tmp_path / "a")
    (root / "src" / "Db.cs").write_text("db.Database.EnsureCreated();")
    absent = {"type": "absent", "pattern": r"EnsureCreated\(", "files": [".cs"]}
    result = check_instructions(root, [{"id": "a", "text": "", "check": absent}, {"id": "b", "text": "", "check": {**absent, "outside": "^src/"}}, {"id": "c", "text": ""}])
    assert [r["result"] for r in result] == ["fail", "pass", "review"]


def test_blinding_removes_traces_and_names(tmp_path, monkeypatch):
    (tmp_path / "candidates").mkdir()
    (tmp_path / "candidates" / "s.json").write_text(json.dumps({"id": "turbo-builder", "name": "Turbo Builder", "source": {"type": "skill", "path": "x"}, "aliases": ["tb-flow"]}))
    monkeypatch.setattr(blind, "CANDIDATES", tmp_path / "candidates")
    work = project(tmp_path / "w")
    (work / ".claude").mkdir()
    (work / ".claude" / "x.md").write_text("secret")
    (work / "docs").mkdir()
    (work / "docs" / "plan.md").write_text("Made with turbo-builder")
    (work / "README.md").write_text("Built by Claude with Turbo Builder and tb-flow.\nCo-Authored-By: Someone")
    hidden = blind.hidden_words()
    blind.copy_submission(work, tmp_path / "out", hidden)
    assert sorted(p.relative_to(tmp_path / "out").as_posix() for p in (tmp_path / "out").rglob("*") if p.is_file()) == ["README.md", "src/Api.cs", "src/App.csproj", "src/Page.razor"]
    assert (tmp_path / "out" / "README.md").read_text() == "Built by [removed] with [removed] and [removed].\n[removed]"
    blind._verify(tmp_path / "out", hidden)
    (tmp_path / "out" / "leak.cs").write_text("// turbo-builder")
    with pytest.raises(BenchError):
        blind._verify(tmp_path / "out", hidden)


def test_a_short_name_is_not_cut_out_of_other_words(tmp_path, monkeypatch):
    (tmp_path / "s.json").write_text(json.dumps({"id": "nob", "name": "Nob", "source": {"type": "skill", "path": "x"}}))
    monkeypatch.setattr(blind, "CANDIDATES", tmp_path)
    assert blind.scrub("The knobs of /nob:plan and nob_x", blind.hidden_words()) == "The knobs of /[removed]:plan and [removed]_x"


def review(score, verdict="met"):
    ids = review_schema("run", criteria())["properties"]["scores"]["required"]
    return {"scores": {i: {"score": score, "reason": "", "evidence": []} for i in ids}, "requirements": [{"id": "R01", "verdict": verdict, "note": ""}], "instructions": [], "findings": [],
            "observed": {"models": {"m": 1}, "efforts": {"high": 1}}, "cost_usd": 0.1, "requested_model": "m", "requested_effort": "high", "origin_guess": "unknown"}


def test_judgement_uses_olympic_scores_majority_and_caps():
    reviews = [review(s, v) for s, v in [(9, "met"), (8, "met"), (8, "partial"), (7, "met"), (2, "missing")]]
    j = judgement(reviews, "run", criteria(), {"build_failed": True, "app_did_not_start": False})
    assert j["scores"]["security"]["score"] == pytest.approx(7.67)
    assert (j["scores"]["requirements"]["score"], j["scores"]["requirements"]["capped_by"]) == (2.0, "build_failed")
    assert j["requirements"] == [{"id": "R01", "verdict": "met", "votes": {"met": 3, "partial": 1, "missing": 1}}]


def test_a_larger_panel_keeps_the_reviews_that_are_there(tmp_path, monkeypatch):
    asked = []

    async def new(_bundle, _scope, number, config, _book):
        asked.append((number, config["model"]))
        return review(2) | {"reviewer": number, "requested_model": config["model"], "observed": {"models": {"claude-other-1": 1}, "efforts": {}}}

    monkeypatch.setattr(judge, "review", new)
    group = lambda model, count: {"model": model, "effort": "high", "count": count, "max_budget_usd": 1}
    first = [review(9) | {"reviewer": n} for n in range(1, 6)]
    reviews = asyncio.run(judge.panel(tmp_path / "bundle", "run", [group("m", 5), group("second", 2)], criteria(), first))
    assert asked == [(6, "second"), (7, "second")] and [r["reviewer"] for r in reviews] == list(range(1, 8))
    j = judgement(reviews, "run", criteria())
    assert (j["reviewers"], j["scores"]["security"]["score"]) == ([{"model": "m", "effort": "high", "count": 5}, {"model": "second", "effort": "high", "count": 2}], 7.6)
    assert [s.split(",")[0] for s in judge.served_by_others(reviews)] == ["Reviewer 6 was asked for second", "Reviewer 7 was asked for second"]


def test_reviews_are_kept_only_under_the_same_criteria():
    smoke, one = Benchmark.load("smoke"), {"model": "m", "effort": "high", "count": 5}
    basis = smoke.review_basis([one])
    assert basis != smoke.review_basis([one, one]) != smoke.review_basis()
    assert judge.reusable({"basis": basis, "reviewer": one}, ["review"], smoke) == ["review"]
    assert judge.reusable({"basis": basis, "reviewers": [one, one]}, ["review"], smoke) == judge.reusable({"basis": "old", "reviewer": one}, ["review"], smoke) == []


def test_reviewers_get_the_skill_and_only_their_criteria():
    run, candidate = reviewer_prompt("run", criteria()), reviewer_prompt("candidate", criteria())
    assert "name: benchmark-review" not in run and "# Review a benchmark submission" in run
    assert '"id": "alignment"' in run and '"id": "repeatability"' not in run
    assert '"id": "repeatability"' in candidate and '"id": "security"' not in candidate


def test_a_benchmark_can_skip_a_criterion():
    book = criteria(Benchmark.load("smoke"))
    assert "design" not in review_schema("run", book)["properties"]["scores"]["required"]
    assert '"id": "design"' not in reviewer_prompt("run", book)


def test_submission_survives_the_loss_of_its_workspace(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "WORK", tmp_path / "work")
    workspace, run = tmp_path / "ws", tmp_path / "run"
    for name in ("src/a.cs", "src/bin/a.dll", ".git/config"):
        (workspace / name).parent.mkdir(parents=True, exist_ok=True)
        (workspace / name).write_text(name)
    config.write_json(run / "run.json", {"workspace": str(workspace)})
    config.archive(workspace, run)
    assert config.submission(run) == workspace
    shutil.rmtree(workspace)
    restored = config.submission(run)
    assert [p.relative_to(restored).as_posix() for p in restored.rglob("*") if p.is_file()] == ["src/a.cs"]


def test_the_output_of_a_build_is_left_out_wherever_it_is(tmp_path, monkeypatch):
    """In a web project it can be in any folder. The project itself says so in .gitignore."""
    monkeypatch.setattr(config, "WORK", tmp_path / "work")
    workspace, run = tmp_path / "ws", tmp_path / "run"
    for name in ("src/table.ts", "packages/react/lib/index.js", "site/wwwroot/data-table.js", "site/wwwroot/style.css", "node_modules/x/index.js"):
        (workspace / name).parent.mkdir(parents=True, exist_ok=True)
        (workspace / name).write_text(name)
    (workspace / ".gitignore").write_text("node_modules/\nlib/\nsite/wwwroot/*.js\n")
    (workspace / "outside").symlink_to("/etc/hostname")
    subprocess.run(["git", "init", "-q"], cwd=workspace, check=True)
    config.write_json(run / "run.json", {"workspace": str(workspace), "as_committed": True})
    config.archive(workspace, run, as_committed=True)
    seen = config.submission(run)
    assert seen != workspace
    assert sorted(p.relative_to(seen).as_posix() for p in seen.rglob("*") if p.is_file()) == [".gitignore", "site/wwwroot/style.css", "src/table.ts"]


def test_scripts_count_in_the_similarity(tmp_path):
    for name, package in (("a", "vite"), ("b", "esbuild")):
        project(tmp_path / name)
        (tmp_path / name / "package.json").write_text(json.dumps({"name": "table", "devDependencies": {package: "1", "typescript": "6"}}))
        (tmp_path / name / "src" / "table.ts").write_text(f"export class DataTable {{ {package} = 1 }}")
    r = compare([tmp_path / "a", tmp_path / "b"])
    assert r["differences"]["packages"] == {"in_all": ["Npgsql", "typescript"], "only_some_1": ["vite"], "only_some_2": ["esbuild"]}
    assert r["aspects"]["types"] == 1.0 and r["aspects"]["code"] < 1


def test_a_check_can_look_in_one_file_by_name(tmp_path):
    root = project(tmp_path / "a")
    (root / "package.json").write_text('{"dependencies": {"react": "^19.0.0"}}')
    (root / "package-lock.json").write_text('{"packages": {"node_modules/tabulator": {}}}')
    check = lambda pattern, kind: check_instructions(root, [{"id": "I", "text": "", "check": {"type": kind, "pattern": pattern, "files": ["package.json"]}}])[0]["result"]
    assert check(r'"react"\s*:\s*"\^19', "present") == "pass" and check("tabulator", "absent") == "pass"


def test_every_check_of_the_table_belongs_to_a_requirement():
    table = Benchmark.load("web-component-table")
    gaps = {d["id"] for d in table.answers()["decisions"] if d.get("deliberate_gap")}
    assert gaps == {r["decision"] for r in table.requirements() if "decision" in r}
    suite = (table.dir / table.manifest["acceptance"]["suite"]).read_text(encoding="utf-8")
    for name in (c for r in table.requirements() for c in r["checks"]):
        assert f"'{name}'" in suite or f"`${{kind}}-{name.split('-', 1)[1]}`" in suite, name
