"""Needs the packages of the group 'pictures': uv run --group pictures pytest"""

import json

import pytest

cv2 = pytest.importorskip("cv2")
np = pytest.importorskip("numpy")

from benchkit import pictures  # noqa: E402


def screen(shift=0, extra=False, lists=3):
    page = np.full((300, 600, 3), 245, np.uint8)
    for n in range(lists):
        x = 20 + n * 190 + shift
        cv2.rectangle(page, (x, 30), (x + 150, 200), (255, 255, 255), -1)
        cv2.putText(page, f"List {n}", (x + 10, 60), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (30, 30, 30), 1, cv2.LINE_AA)
        cv2.rectangle(page, (x + 10, 80), (x + 140, 130), (200, 120, 40 * n), -1)
    if extra:
        cv2.rectangle(page, (240, 230), (360, 270), (40, 40, 200), -1)
    return page


def alike(a, b, **spec):
    return pictures.compare(a, b, spec)[0]


def test_the_same_or_slightly_moved_is_close_and_missing_content_is_not():
    assert alike(screen(), screen()) == pytest.approx(100)
    assert alike(screen(), screen(shift=5)) > 95
    assert alike(screen(), screen(lists=2)) < 85
    assert alike(screen(), np.full((300, 600, 3), 245, np.uint8)) < 10


def test_the_heatmap_marks_only_what_was_added():
    _, there, back = pictures.compare(screen(extra=True), screen(), {})
    assert there[235:265, 245:355].mean() > 0.5 and there[30:180].max() < 0.05 and back.max() < 0.05
    drawn = pictures.draw(screen(extra=True), there)
    assert drawn[250, 300, 2] > drawn[250, 300, 0] + 60 and abs(int(drawn[100, 60, 2]) - int(drawn[100, 60, 0])) < 5


def test_ignored_places_do_not_count():
    assert alike(screen(extra=True), screen(), ignore=[[215, 205, 385, 295]]) == pytest.approx(100)


def test_the_dialog_is_cut_out_of_the_dimmed_page():
    page = np.full((300, 600, 3), 120, np.uint8)
    page[50:250, 100:400] = 255
    page[10:20, 10:20] = 255
    assert pictures.dialog(page).shape == (200, 300, 3)
    with pytest.raises(pictures.BenchError, match="no white dialog"):
        pictures.dialog(np.full((300, 600, 3), 120, np.uint8))


def test_notes_survive_a_new_comparison(tmp_path, monkeypatch):
    class Case:
        id, dir, manifest = "case", tmp_path / "case", {"pictures": [{"name": "board", "title": "Board"}]}
    (Case.dir / "reference").mkdir(parents=True)
    cv2.imwrite(str(Case.dir / "reference" / "board.png"), cv2.resize(screen(), None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC))
    runs = [{"run_id": f"run-{n}", "candidate": {"key": key}} for n, key in ((1, "a@m/high"), (2, "a@m/high"), (3, "b@m/high"))]
    for n, page in ((1, screen()), (2, screen(extra=True)), (3, screen(lists=2))):
        (tmp_path / "case" / f"run-{n}" / "screenshots").mkdir(parents=True)
        cv2.imwrite(str(tmp_path / "case" / f"run-{n}" / "screenshots" / "board.png"), page)
    monkeypatch.setattr(pictures, "RESULTS", tmp_path)
    out = tmp_path / "out"
    first = pictures.make(Case, runs, out, processes=1)
    a, b = first["skills"]
    assert a["design"] > b["design"] and a["own"] < 97 and b["own"] is None and b["own_image"] is None and a["runs"] == 2
    assert all((out / n).is_file() for n in (a["design_image"], a["own_image"], b["design_image"]))
    whole, = first["all"]
    assert whole["runs"] == 3 and b["design"] < whole["design"] < a["design"] and first["pictures"][0]["all"] == "Board, all runs together"
    drawn = cv2.imread(str(out / whole["design_image"]))
    assert drawn.shape[1] == 2 * whole["width"], "the design keeps its pixels"
    first["text"], first["skills"][0]["note"], whole["note"] = "- Written by hand", "A red box.", "Fewer lists in 1 of 3 runs."
    (out / "pictures.json").write_text(json.dumps(first))
    again = pictures.make(Case, runs, out, processes=1)
    assert again["text"] == "- Written by hand" and [s["note"] for s in again["skills"]] == ["A red box.", ""]
    assert again["all"][0]["note"] == "Fewer lists in 1 of 3 runs."
