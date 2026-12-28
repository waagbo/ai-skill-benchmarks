import pytest

from benchkit.scoring import curve, leaderboard, measured_scores, olympic, overall


def test_olympic_drops_one_best_and_one_worst():
    r = olympic([10, 6, 7, 8, 1])
    assert (r["score"], r["dropped"], r["spread"], r["counted_spread"]) == (7.0, [1, 10], 9, 2)


def test_olympic_drops_only_one_of_several_equal_extremes():
    assert olympic([9, 9, 9, 5, 5])["score"] == pytest.approx(7.67)


def test_olympic_needs_three():
    with pytest.raises(ValueError):
        olympic([5, 6])


def test_curve_ends_and_middle():
    assert (curve(5, 10, 160), curve(10, 10, 160), curve(160, 10, 160), curve(900, 10, 160)) == (10.0, 10.0, 1.0, 1.0)
    assert curve(40, 10, 160) == 5.5  # halfway on a logarithmic scale


def test_zero_interruptions_is_the_best_score():
    metrics = {"time": {"agent_seconds": 60}, "interaction": {"developer_seconds": 0, "interruptions": 0, "question_accuracy": None}, "cost": {"cost_usd": None}}
    curves = {k: {"target": 2, "ceiling": 40} for k in ("agent_time", "developer_time", "interruptions", "cost")}
    s = measured_scores(metrics, curves)
    assert s["interruptions"] == s["developer_time"] == 10.0
    assert s["cost"] is None and s["question_accuracy"] is None


def test_missing_metric_gives_its_weight_away():
    assert overall({"a": 8, "b": None}, {"a": 50, "b": 50}) == 80.0
    assert overall({"a": None}, {"a": 100}) is None


def run(key, ident, score):
    return {"candidate": {"key": key}, "run_id": ident, "scores": {"a": score}, "raw": {"minutes": score}}


def test_leaderboard_averages_runs_and_adds_repeatability():
    runs = [run("x", "1", 8), run("x", "2", 6), run("x", "3", 7), run("y", "4", 7)]
    rows = leaderboard(runs, {"x": {"score": 9.0}}, {"a": 50, "repeatability": 50}, expected_runs=3)
    assert [(r["key"], r["overall"], r["provisional"], r["rank"]) for r in rows] == [("x", 80.0, False, 1), ("y", 70.0, True, 2)]
    assert rows[0]["run_totals"] == {"1": 85.0, "2": 75.0, "3": 80.0}


def test_two_runs_are_provisional():
    rows = leaderboard([run("x", "1", 8), run("x", "2", 8)], {"x": {"score": 9.0}}, {"a": 50, "repeatability": 50}, expected_runs=3)
    assert rows[0]["provisional"]
