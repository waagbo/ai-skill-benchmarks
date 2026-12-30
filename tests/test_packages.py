"""Reviews from another service: what the model can reach, and the way of a package to the other environment and back."""

import io
import json
import tarfile
import urllib.error

import pytest

from benchkit import blind, cli, config, judge, mistral, packages
from benchkit.config import BenchError, Benchmark, criteria, read_json, write_json

SEAT = {"service": "mistral", "model": "other", "effort": "high", "count": 2, "max_budget_usd": 1, "price_per_million": {"input": 1, "cached_input": 0.1, "output": 2}}
FIRST = {"model": "m", "effort": "high", "count": 3, "max_budget_usd": 1}


def content(score):
    schema = judge.review_schema("run", criteria())["properties"]
    return {"summary": "", "scores": {i: {"score": score, "reason": "", "evidence": []} for i in schema["scores"]["required"]}, "origin_guess": "unknown", "requirements": [], "instructions": [], "findings": []}


def service(monkeypatch, *turns):
    """Answers like the service, with one list of tool calls for each turn. Returns what it was sent."""
    sent, turns = [], list(turns)

    def call(path, body=None):
        if path == "/models":
            return {"data": [{"id": "small", "name": "small-1"}, {"id": "other", "name": "other-4-1", "aliases": []}]}
        sent.append(json.loads(json.dumps(body)))
        calls = [{"id": f"c{n}", "function": {"name": name, "arguments": json.dumps(given)}} for n, (name, given) in enumerate(turns.pop(0) if len(turns) > 1 else turns[0])]
        return {"model": "other", "usage": {"prompt_tokens": 1000, "completion_tokens": 100, "prompt_tokens_details": {"cached_tokens": 400}}, "choices": [{"message": {"role": "assistant", "content": "", "tool_calls": calls}}]}

    monkeypatch.setattr(mistral, "_call", call)
    return sent


@pytest.fixture
def bundle(tmp_path):
    (tmp_path / "secret.txt").write_text("the key")
    folder = tmp_path / "bundle"
    (folder / "submission" / "src").mkdir(parents=True)
    (folder / "submission" / "src" / "Api.cs").write_text("class Api\n{\n    int Total => 1;\n}\n")
    (folder / "shot.png").write_bytes(b"\x89PNG")
    (folder / "way-out").symlink_to(tmp_path / "secret.txt")
    return folder


def test_the_reviewer_sees_the_folder_and_nothing_else(bundle):
    use = lambda name, **given: mistral.use(bundle, name, given)
    assert use("Read", file_path="submission/src/Api.cs", offset=3, limit=1) == "3\t    int Total => 1;\n(4 lines in all)"
    assert use("Grep", pattern=r"Total\s", glob="*.cs") == "submission/src/Api.cs:3:    int Total => 1;\n"
    assert use("Glob", pattern="**/*.cs") == "submission/src/Api.cs"
    assert use("Read", file_path="shot.png")[1]["image_url"].startswith("data:image/png;base64,")
    for name, given in [("Read", {"file_path": "../secret.txt"}), ("Read", {"file_path": str(bundle.parent / "secret.txt")}), ("Read", {"file_path": "way-out"}), ("Grep", {"pattern": "key", "path": ".."}),
                        ("Grep", {"pattern": "key"}), ("Grep", {"pattern": "--file=../secret.txt"}), ("Glob", {"pattern": "../*"}), ("Glob", {"pattern": "way*"}), ("Bash", {"command": "id"}), ("Read", {}), ("Grep", {"pattern": "("}), ("Read", "text")]:
        answer = mistral.use(bundle, name, given)
        assert "the key" not in str(answer) and "secret.txt" not in str(answer).replace("--file=../secret.txt", ""), (name, given, answer)


def test_a_review_is_corrected_before_it_counts(bundle, monkeypatch):
    schema = judge.review_schema("run", criteria())
    wrong = content(8)
    wrong["scores"]["security"]["score"] = 11
    sent = service(monkeypatch, [("Read", {"file_path": "submission/src/Api.cs"})], [], [(mistral.FINISH, wrong)], [(mistral.FINISH, content(8))])
    result = mistral.review(bundle, "How to review", "Review this.", schema, SEAT)
    assert (result["scores"]["security"]["score"], result["observed"]["models"], result["cost_usd"]) == (8, {"other-4-1": 4}, 4 * (600 + 40 + 200) / 1e6)
    last = sent[-1]["messages"]
    assert [m["role"] for m in last] == ["system", "user", "assistant", "tool", "user", "assistant", "tool"]  # the empty answer is left out
    assert "class Api" in last[3]["content"] and "scores/security/score: 11 is greater" in last[-1]["content"]
    with pytest.raises(BenchError, match="cost more"):
        service(monkeypatch, [("Glob", {"pattern": "*"})])
        mistral.review(bundle, "", "", schema, {**SEAT, "max_budget_usd": 0.002})


def test_a_review_answers_every_entry(bundle, monkeypatch):
    finding = lambda i, category: {"id": i, "category": category}
    for name, entries in {"requirements": [{"id": "R01"}], "instructions": [{"id": "I01"}, {"id": "I02"}], "static-analysis": {"findings": [finding("F001", "security"), finding("F002", "quality")]}}.items():
        write_json(bundle / "evidence" / f"{name}.json", entries)
    verdict = lambda i, v: {"id": i, "verdict": v, "note": ""}
    part = content(8) | {"requirements": [verdict("R01", "met")], "instructions": [verdict("I02", "followed")]}
    whole = part | {"instructions": [verdict("I01", "followed"), verdict("I02", "followed")], "findings": [verdict("F001", "false_positive")]}
    sent = service(monkeypatch, [(mistral.FINISH, part)], [(mistral.FINISH, whole)])
    assert mistral.review(bundle, "", "", judge.review_schema("run", criteria()), SEAT)["findings"] == whole["findings"]
    assert sent[-1]["messages"][-1]["content"].endswith("there is no verdict for I01, F001")


def test_a_passing_error_of_the_service_is_tried_again(monkeypatch):
    monkeypatch.setattr(mistral.time, "sleep", lambda _: None)
    answers = []

    def urlopen(request, timeout):
        if (code := answers.pop(0)) != 200:
            raise urllib.error.HTTPError(request.full_url, code, "", {}, io.BytesIO(b"why"))
        return io.BytesIO(b'{"data": []}')

    monkeypatch.setattr(mistral.urllib.request, "urlopen", urlopen)
    answers += [520, 429, 503, 200]
    assert mistral._call("/models") == {"data": []} and answers == []
    answers += [400, 200]
    with pytest.raises(BenchError, match="400: why"):
        mistral._call("/models")
    assert answers == [200]


def test_the_exact_version_is_recorded(bundle, monkeypatch):
    schema = judge.review_schema("run", criteria())
    observed = lambda model: mistral.review(bundle, "", "", schema, {**SEAT, "model": model})["observed"]["models"]
    service(monkeypatch, [(mistral.FINISH, content(8))])
    assert observed("other") == {"other-4-1": 1}
    assert observed("newer") == {"other": 1}  # another model answered, and that must stay visible
    answer = mistral._call

    def call(path, body=None):
        if path == "/models":
            raise BenchError("Mistral cannot be reached")
        return answer(path, body)

    monkeypatch.setattr(mistral, "_call", call)
    assert observed("other") == {"other": 1}


def test_a_broken_picture_does_not_stop_the_review(bundle, monkeypatch):
    sent = service(monkeypatch, [("Read", {"file_path": "shot.png"}), ("Glob", {"pattern": "*.png"})], [(mistral.FINISH, content(8))])
    accept = mistral._call

    def call(path, body=None):
        if body and "image_url" in json.dumps(body["messages"]):
            raise BenchError("Mistral answered 400: Image could not be loaded as a valid image")
        return accept(path, body)

    monkeypatch.setattr(mistral, "_call", call)
    schema = judge.review_schema("run", criteria())
    assert mistral.review(bundle, "", "", schema, SEAT)["observed"]["models"] == {"other-4-1": 2}
    assert "cannot be opened" in sent[-1]["messages"][-2]["content"] and sent[-1]["messages"][-1]["content"] == "shot.png"
    monkeypatch.setattr(mistral, "_call", lambda *_: (_ for _ in ()).throw(BenchError("Mistral answered 402")))
    with pytest.raises(BenchError, match="402"):
        mistral.review(bundle, "", "", schema, SEAT)


def test_a_package_goes_there_and_back(tmp_path, monkeypatch, capsys):
    smoke, results = Benchmark.load("web-component-table"), tmp_path / "results"
    for module in (cli, packages, config):
        monkeypatch.setattr(module, "RESULTS", results)
    monkeypatch.setattr(blind, "WORK", tmp_path / "work")
    monkeypatch.setattr(packages, "WORK", tmp_path / "work")
    monkeypatch.setattr(blind.tempfile, "gettempdir", lambda: str(tmp_path / "tmp"))
    settings = {**config.harness_config(), "reviewers": [FIRST, SEAT]}
    monkeypatch.setattr(config, "harness_config", lambda *_: settings)
    app, run = tmp_path / "app", results / smoke.id / "2027-helper-other"
    app.mkdir()
    (app / "table.ts").write_text("// Made by Kari\nexport const rows = 1;")
    write_json(run / "run.json", {"run_id": "2027-helper-other", "status": "completed", "workspace": str(app), "benchmark": {"fingerprint": smoke.fingerprint()}, "candidate": {}})
    write_json(run / "static-analysis.json", {"build": {"succeeded": True}})
    write_json(run / "acceptance.json", {"started": True, "checks": []})
    write_json(run / "instructions.json", [])
    (run / "events.jsonl").write_text("")
    old = [{"reviewer": n, "requested_model": "m", "requested_effort": "high", "observed": {"models": {"m": 1}, "efforts": {}}, "cost_usd": 1, **content(9)} for n in (1, 2, 3)]
    for r in old:
        write_json(run / "reviews" / f"reviewer-{r['reviewer']}.json", r)
    write_json(run / "judgement.json", {"basis": smoke.review_basis([FIRST]), "reviewer": FIRST})

    out = tmp_path / "packages"
    assert cli.main(["export-reviews", "-b", smoke.id, "--folder", str(out), "--private", "kari"]) == 1
    assert "A private word is in" in capsys.readouterr().err
    assert cli.main(["export-reviews", "-b", smoke.id, "--folder", str(out)]) == 0
    (package,) = out.iterdir()
    names = tarfile.open(package / "bundle.tar.gz").getnames()
    assert "bundle/submission/table.ts" in names and "2027-helper" not in (package / "review.json").read_text()
    assert cli.main(["judge", "-b", smoke.id]) == 0  # the seats of the other service stay empty
    assert "2 more are made in another environment" in capsys.readouterr().out and read_json(run / "judgement.json")["basis"] != smoke.review_basis()

    service(monkeypatch, [(mistral.FINISH, content(6) | {"requirements": [{"id": r["id"], "verdict": "met", "note": ""} for r in smoke.requirements()]})])
    task = read_json(package / "review.json")  # numbers from another panel, and a review that nobody asked for any more
    write_json(package / "review.json", {**task, "seats": [{**s, "reviewer": s["reviewer"] + 7} for s in task["seats"]]})
    write_json(package / "reviewer-8.json", {**old[0], "reviewer": 8, "requested_model": "third"})
    assert cli.main(["make-reviews", "--folder", str(out)]) == cli.main(["import-reviews", "-b", smoke.id, "--folder", str(out)]) == cli.main(["judge", "-b", smoke.id]) == 0
    result = read_json(run / "judgement.json")
    assert (result["basis"], result["scores"]["security"]["scores"], result["scores"]["security"]["score"]) == (smoke.review_basis(), [9, 9, 9, 6, 6], 8.0)
    assert [(g["model"], g["count"]) for g in result["reviewers"]] == [("m", 3), ("other", 2)]
    assert sorted(f.name for f in (run / "reviews").iterdir()) == [f"reviewer-{n}.json" for n in range(1, 6)]
    assert packages.collect(smoke, out) == []  # a second time adds nothing

    settings["reviewers"] = [FIRST, {**SEAT, "paused": True}]
    assert cli.main(["judge", "-b", smoke.id]) == 0
    paused = read_json(run / "judgement.json")
    assert (paused["basis"], paused["scores"]["security"]["scores"]) == (smoke.review_basis(), [9, 9, 9]) and paused["basis"] != result["basis"]
    assert len(list((run / "reviews").iterdir())) == 5 and cli.main(["export-reviews", "-b", smoke.id, "--folder", str(tmp_path / "none")]) == 0
    assert not list((tmp_path / "none").glob("*")), "a paused reviewer gets nothing to do"
    settings["reviewers"] = [FIRST, SEAT]
    assert cli.main(["judge", "-b", smoke.id]) == 0 and read_json(run / "judgement.json") == result  # nothing is lost, and nothing was made again
    assert mistral.invalid(content(6), judge.review_schema("run", criteria())) == "" and packages.make(out) == []
