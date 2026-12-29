"""Reviews that are made in another environment, because the key for the service must be out of reach of the agents under test.

A package holds one blinded submission and what to do with it. It does not say which run it is. Only this machine knows that."""

from __future__ import annotations

import re
import tarfile
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from .blind import TEXT, bundle_candidate, bundle_run
from .config import RESULTS, WORK, BenchError, Benchmark, criteria, harness_config, read_json, write_json
from .judge import TASKS, missing_seats, review_schema, reviewer_prompt
from .mistral import invalid, review

SERVICES = {"mistral": review}


def export(benchmark: Benchmark, folders: list[Path], target: Path, private: list[str]) -> list[str]:
    """One package for every run, and for every comparison of runs, that lacks a review from another service."""
    made = []
    for folder in folders:
        reviews = [read_json(f) for f in (folder / "reviews").glob("reviewer-*.json")]
        if seats := _elsewhere(benchmark, reviews):
            made.append(_package(benchmark, "run", *bundle_run(benchmark, folder), seats, target, private))
    for file in sorted((RESULTS / benchmark.id / "candidates").glob("*/repeatability.json")):
        known = read_json(file)
        runs = [RESULTS / benchmark.id / r for r in known["run_ids"]]
        if set(runs) <= set(folders) and (seats := _elsewhere(benchmark, known["reviews"])):
            made.append(_package(benchmark, "candidate", *bundle_candidate(benchmark, runs, known["similarity"]), seats, target, private))
    return made


def _elsewhere(benchmark: Benchmark, reviews: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [s for s in missing_seats(harness_config(benchmark)["reviewers"], reviews) if s.get("service")]


def _package(benchmark: Benchmark, scope: str, ident: str, bundle: Path, seats: list[dict[str, Any]], target: Path, private: list[str]) -> str:
    words = re.compile("|".join(map(re.escape, private)) or r"(?!)", re.I)
    for path in bundle.rglob("*"):
        if words.search(path.relative_to(bundle).as_posix()) or (path.is_file() and path.suffix.lower() in TEXT and words.search(path.read_text(encoding="utf-8", errors="replace"))):
            raise BenchError(f"A private word is in {path}")
    book = criteria(benchmark)
    write_json(target / ident / "review.json", {"scope": scope, "prompt": reviewer_prompt(scope, book), "task": TASKS[scope], "schema": review_schema(scope, book), "seats": seats})
    with tarfile.open(target / ident / "bundle.tar.gz", "w:gz") as archive:
        archive.add(bundle, "bundle")
    return ident


def make(folder: Path) -> list[Path]:
    """Makes the reviews that are missing in the packages of a folder."""
    made = []
    for file in sorted(folder.glob("*/review.json")):
        package = read_json(file)
        seats = [s for s in package["seats"] if not (file.parent / f"reviewer-{s['reviewer']}.json").exists()]
        if not seats:
            continue
        with tempfile.TemporaryDirectory(prefix="bench-review-") as tmp:
            with tarfile.open(file.parent / "bundle.tar.gz") as archive:
                archive.extractall(tmp, filter="data")

            def one(seat: dict[str, Any]) -> Path:
                target = file.parent / f"reviewer-{seat['reviewer']}.json"
                write_json(target, {"reviewer": seat["reviewer"], **SERVICES[seat["service"]](Path(tmp) / "bundle", package["prompt"], package["task"], package["schema"], seat)})
                return target

            with ThreadPoolExecutor() as pool:
                made += pool.map(one, seats)
    return made


def collect(benchmark: Benchmark, folder: Path) -> list[str]:
    """Puts each review in the empty seat it was made for. 'bench judge' and 'bench repeatability' then count them."""
    done, panel = [], harness_config(benchmark)["reviewers"]
    for file in sorted(folder.glob("*/reviewer-*.json")):
        result, sealed = read_json(file), read_json(WORK / "sealed" / f"{file.parent.name}.json")
        scope = "run" if "run_id" in sealed else "candidate"
        schema = review_schema(scope, criteria(benchmark))
        if problem := invalid({k: v for k, v in result.items() if k in schema["properties"]}, schema):
            raise BenchError(f"{file} is not a valid review: {problem}")
        if scope == "run":
            reviews = RESULTS / benchmark.id / sealed["run_id"] / "reviews"
            there = [read_json(f) for f in reviews.glob("reviewer-*.json")]  # none, if the run belongs to another benchmark
            if there and (number := _seat(panel, there, result)):
                write_json(reviews / f"reviewer-{number}.json", {**result, "reviewer": number})
                done.append(sealed["run_id"])
            continue
        for target in (RESULTS / benchmark.id / "candidates").glob("*/repeatability.json"):
            known = read_json(target)
            if known["run_ids"] == sealed["run_ids"] and (number := _seat(panel, known["reviews"], result)):
                write_json(target, {**known, "reviews": [*known["reviews"], {**result, "reviewer": number}]})
                done.append(known["key"])
    return done


def _seat(panel: list[dict[str, Any]], there: list[dict[str, Any]], result: dict[str, Any]) -> int | None:
    """The number of the empty seat for this review. None if it is there already, or if the panel has changed since."""
    return next((s["reviewer"] for s in missing_seats(panel, there) if (s["model"], s["effort"]) == (result["requested_model"], result["requested_effort"])), None)
