"""Measures how close the screens of the runs are to the reference design and to each other, and draws where they differ.

A picture is cut into small blocks. Every block with content is looked for near the same place in the other picture, so a part that
moved a little still counts as the same, and only changed, missing or added content counts as different. The result is evidence for
the reader of the report. No score uses it."""

from __future__ import annotations

import itertools
import re
from multiprocessing import get_context
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from .config import RESULTS, BenchError, Benchmark, read_json, write_json

BLOCK, STEP = 24, 12  # pixels
SIDEWAYS, REACH = 24, 32  # how far a block may have moved: left or right, and up or down unless the test case says otherwise
EMPTY = 2  # contrast in Lab units, below which a block has no content
RED = np.array([15, 60, 215], np.float32)  # blue, green, red
Picture = np.ndarray


def load(file: Path, spec: dict[str, Any], width: int | None = None) -> Picture:
    """The part of a screenshot that is compared. 'width' brings a reference with more pixels to the size of the screenshots."""
    if (picture := cv2.imread(str(file))) is None:
        raise BenchError(f"Cannot read the picture {file}")
    if width and width != picture.shape[1]:
        picture = cv2.resize(picture, (width, round(picture.shape[0] * width / picture.shape[1])), interpolation=cv2.INTER_AREA)
    return dialog(picture) if spec.get("crop") == "dialog" else picture


def dialog(picture: Picture) -> Picture:
    """The largest white area, which is the dialog when the page behind it is dimmed."""
    count, _, areas, _ = cv2.connectedComponentsWithStats((picture.min(axis=2) >= 250).astype(np.uint8))
    if count < 2:
        raise BenchError("There is no white dialog in the picture")
    x, y, w, h = areas[1 + areas[1:, cv2.CC_STAT_AREA].argmax()][:4]
    return picture[y:y + h, x:x + w]


def _lab(picture: Picture) -> Picture:
    return cv2.cvtColor(cv2.GaussianBlur(picture, (0, 0), 0.8).astype(np.float32) / 255, cv2.COLOR_BGR2Lab)


def _alike(p: Picture, q: Picture) -> float:
    """1 is the same. Structure over all three Lab channels together, times how close the average colours are."""
    mean_p, mean_q = p.mean((0, 1)), q.mean((0, 1))
    together = ((p - mean_p) * (q - mean_q)).mean((0, 1)).sum()
    alone = ((p - mean_p) ** 2).mean((0, 1)).sum() + ((q - mean_q) ** 2).mean((0, 1)).sum()
    return max(0.0, (2 * together + 1) / (alone + 1) / (1 + (np.linalg.norm(mean_p - mean_q) / 15) ** 2))


def blocks(a: Picture, b: Picture, spec: dict[str, Any]) -> list[tuple[float, float, int, int]]:
    """For every block with content in 'a': how alike the best match in 'b' is, its weight, and its place."""
    reach, found = spec.get("reach", REACH), []
    la, lb = _lab(a), _lab(b)
    (height, width), (high, wide) = la.shape[:2], lb.shape[:2]
    around = cv2.copyMakeBorder(lb, reach, reach + max(0, height - high), SIDEWAYS, SIDEWAYS + max(0, width - wide), cv2.BORDER_CONSTANT, value=(50, 0, 0))
    dy, dx = np.mgrid[-reach:reach + 1, -SIDEWAYS:SIDEWAYS + 1]
    for y in range(0, height - BLOCK + 1, STEP):
        for x in range(0, width - BLOCK + 1, STEP):
            block = la[y:y + BLOCK, x:x + BLOCK]
            contrast = float(np.sqrt(block.var((0, 1)).sum()))
            if contrast < EMPTY or any(x < r and x + BLOCK > l and y < bottom and y + BLOCK > top for l, top, r, bottom in spec.get("ignore", [])):
                continue
            window = around[y:y + BLOCK + 2 * reach, x:x + BLOCK + 2 * SIDEWAYS]
            match = -cv2.matchTemplate(window, block, cv2.TM_SQDIFF) - 2 * np.hypot(dy, dx)  # of equal matches, the nearest
            j, i = np.unravel_index(match.argmax(), match.shape)
            found.append((_alike(block, window[j:j + BLOCK, i:i + BLOCK]), min(contrast, 10.0), x, y))
    return found


def compare(a: Picture, b: Picture, spec: dict[str, Any]) -> tuple[float, Picture, Picture]:
    """Share of the content of both pictures that is also in the other one, out of 100, and where each picture has content that the other one lacks (0 to 1)."""
    there, back = blocks(a, b, spec), blocks(b, a, spec)
    weight = sum(w for _, w, _, _ in there + back)
    return 100 * sum(v * w for v, w, _, _ in there + back) / weight if weight else 100.0, _field(a, there), _field(b, back)


def _field(picture: Picture, found: list[tuple[float, float, int, int]]) -> Picture:
    lost, weight = np.zeros(picture.shape[:2], np.float32), np.zeros(picture.shape[:2], np.float32)
    for alike, w, x, y in found:
        lost[y:y + BLOCK, x:x + BLOCK] += (1 - alike) * w
        weight[y:y + BLOCK, x:x + BLOCK] += w
    return lost / np.maximum(weight, 1e-6)


def _fit(picture: Picture, height: int, width: int, fill: int = 0) -> Picture:
    out = np.full((height, width) + picture.shape[2:], fill, picture.dtype)
    part = picture[:height, :width]
    out[:part.shape[0], :part.shape[1]] = part
    return out


def draw(back: Picture, heat: Picture) -> Picture:
    """The picture in light grey, with red where it differs. The picture can have more pixels than the heat."""
    heat, scale = cv2.GaussianBlur(heat, (0, 0), 5), back.shape[1] / heat.shape[1]
    if scale != 1:
        heat = cv2.resize(heat, (back.shape[1], back.shape[0]), interpolation=cv2.INTER_LINEAR)
    grey = 120 + np.repeat(cv2.cvtColor(back, cv2.COLOR_BGR2GRAY).astype(np.float32)[..., None], 3, 2) * 0.53
    strength = np.clip(heat, 0, 1)[..., None] * 0.85
    return (grey * (1 - strength) + RED * strength).clip(0, 255).astype(np.uint8)


def _job(task: tuple[str, str, Picture, Picture, dict[str, Any]]) -> tuple[tuple[str, str], tuple[float, Picture, Picture]]:
    cv2.setNumThreads(1)
    a, b, first, second, spec = task
    return (a, b), compare(first, second, spec)


def make(benchmark: Benchmark, runs: list[dict[str, Any]], out: Path, processes: int = 4) -> dict[str, Any]:
    """Compares the pictures that the test case names. Notes and text from an earlier time stay, because a person wrote them."""
    if not (specs := benchmark.manifest.get("pictures")):
        raise BenchError(f"{benchmark.id} names no pictures to compare. Add 'pictures' to its benchmark.json")
    earlier = read_json(out / "pictures.json") if (out / "pictures.json").exists() else {}
    notes = {(s.get("key"), s["picture"]): s.get("note", "") for s in [*earlier.get("skills", []), *earlier.get("all", [])]}
    groups: dict[str, list[str]] = {}
    for r in runs:
        groups.setdefault(r["candidate"]["key"], []).append(r["run_id"])
    out.mkdir(parents=True, exist_ok=True)
    skills, together = [], []
    for spec in specs:
        file = f"{spec['name']}.png"
        whole = {r["run_id"]: cv2.imread(str(RESULTS / benchmark.id / r["run_id"] / "screenshots" / file)) for r in runs}
        if missing := [r for r, p in whole.items() if p is None]:
            raise BenchError(f"These runs have no screenshot {file}: {', '.join(missing)}")
        design = load(benchmark.dir / "reference" / file, spec, next(iter(whole.values())).shape[1])
        screens = {r: load(RESULTS / benchmark.id / r / "screenshots" / file, spec) for r in whole}
        if spec.get("crop") != "dialog":
            screens = {r: p[:design.shape[0]] for r, p in screens.items()}
        tasks = [(r, "design", p, design, spec) for r, p in screens.items()]
        tasks += [(a, b, screens[a], screens[b], spec) for own in groups.values() for a, b in itertools.combinations(own, 2)]
        with get_context("spawn").Pool(processes) as pool:  # a forked process would wait forever for the threads of OpenCV
            found = dict(pool.imap_unordered(_job, tasks))
        everything = [design, *screens.values()]
        width = max(p.shape[1] for p in everything)
        height = min(max(p.shape[0] for p in everything), max(_bottom(p) for p in everything) + 24)
        place = lambda *fields: np.max([_fit(f, height, width) for f in fields], 0)
        # All runs in one picture, on top of the design, which is sharper than a screenshot.
        sharp = load(benchmark.dir / "reference" / file, spec)
        scale = max(1, round(sharp.shape[1] / design.shape[1]))
        back = _fit(cv2.resize(sharp, (design.shape[1] * scale, design.shape[0] * scale), interpolation=cv2.INTER_AREA), height * scale, width * scale, 240)
        cv2.imwrite(str(out / f"{spec['name']}-all-design.png"), draw(back, np.mean([place(*found[r, "design"][1:]) for r in screens], 0)))
        together.append({"picture": spec["name"], "runs": len(screens), "design": round(float(np.mean([found[r, "design"][0] for r in screens])), 1),
                         "design_image": f"{spec['name']}-all-design.png", "width": width, "height": height, "note": notes.get((None, spec["name"]), "")})
        for key, own in groups.items():
            against = {r: place(*found[r, "design"][1:]) for r in own}
            typical = sorted(own, key=lambda r: against[r].mean())[len(own) // 2]
            back, name = _fit(screens[typical], height, width, 240), f"{spec['name']}-{re.sub(r'[^a-z0-9]+', '-', key.lower()).strip('-')}"
            entry = {"key": key, "picture": spec["name"], "runs": len(own), "design": round(float(np.mean([found[r, "design"][0] for r in own])), 1), "own": None,
                     "design_image": f"{name}-design.png", "own_image": None, "note": notes.get((key, spec["name"]), "")}
            cv2.imwrite(str(out / entry["design_image"]), draw(back, np.mean(list(against.values()), 0)))
            if pairs := list(itertools.combinations(own, 2)):
                entry |= {"own": round(float(np.mean([found[p][0] for p in pairs])), 1), "own_image": f"{name}-own.png"}
                seen = [_fit(f, height, width) for p in pairs if typical in p for f in found[p][1:]]
                cv2.imwrite(str(out / entry["own_image"]), draw(back, np.mean(seen, 0)))
            skills.append(entry)
    result = {"runs": sorted(r["run_id"] for r in runs), "text": earlier.get("text", ""), "pictures": [{"name": s["name"], "title": s["title"], "all": s.get("all", f"{s['title']}, all runs together")} for s in specs],
              "all": together, "skills": skills}
    write_json(out / "pictures.json", result)
    return result


def _bottom(picture: Picture) -> int:
    """The last row that is not one even colour."""
    rows = np.flatnonzero(picture.std(axis=1).max(axis=1) > 1)
    return int(rows[-1]) + 1 if len(rows) else 0
