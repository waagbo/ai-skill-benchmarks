"""Moves results between machines through the repository, without naming the models in it.

Every model name becomes a placeholder. The list of names stays outside the repository and travels another way.
With that list, unpacking gives back exactly the files that were packed."""

from __future__ import annotations

import io
import re
import tarfile
from pathlib import Path

from .config import BenchError

MODEL = re.compile(rb"claude-[a-z]+-\d[\w.-]*\w|(?:mistral|magistral|devstral|ministral|deepseek)-[a-z0-9][\w.-]*\w|\b(?:sonnet|opus|haiku|fable)\b(?:[ -]\d+(?:\.\d+)*)?", re.I)
PLACEHOLDER = re.compile(rb"@@model-\d+@@")
LEFT_BEHIND = {"transcript.jsonl", "workspace.tar.gz"}  # too large, and not needed for the report


class _Names:
    def __init__(self, names: dict[str, str] | None = None):
        self.placeholders = {original.encode(): key.encode() for key, original in (names or {}).items()}

    def hide(self, data: bytes) -> bytes:
        if PLACEHOLDER.search(data):
            raise BenchError("The results contain a text that looks like a placeholder")
        return MODEL.sub(lambda m: self.placeholders.setdefault(m[0], b"@@model-%d@@" % (len(self.placeholders) + 1)), data)

    def show(self, data: bytes) -> bytes:
        originals = {key: original for original, key in self.placeholders.items()}
        return PLACEHOLDER.sub(lambda m: originals[m[0]], data)

    @property
    def table(self) -> dict[str, str]:
        return {key.decode(): original.decode() for original, key in self.placeholders.items()}


def _convert(data: bytes, name: str, change) -> bytes:
    if name.endswith(".tar.gz"):
        out = io.BytesIO()
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as old, tarfile.open(fileobj=out, mode="w:gz") as new:
            for member in old:
                content = _convert(old.extractfile(member).read(), member.name, change) if member.isfile() else None
                member.name, member.linkname = change(member.name.encode()).decode(), change(member.linkname.encode()).decode()
                member.pax_headers = {}
                member.size = len(content) if content is not None else 0
                new.addfile(member, io.BytesIO(content) if content is not None else None)
        return out.getvalue()
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        return data  # a picture or another binary file
    return change(data)


def _copy(source: Path, target: Path, change) -> None:
    for file in sorted(p for p in source.rglob("*") if p.is_file() and p.name not in LEFT_BEHIND):
        destination = target / change(file.relative_to(source).as_posix().encode()).decode()
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(_convert(file.read_bytes(), file.name, change))


def pack(runs: list[Path], target: Path) -> dict[str, str]:
    """Copies runs without model names. Returns the names, by placeholder."""
    names = _Names()
    for run in runs:
        _copy(run, target / names.hide(run.name.encode()).decode(), names.hide)
    return names.table


def unpack(source: Path, names: dict[str, str], target: Path) -> list[Path]:
    known = _Names(names)
    done = []
    for run in sorted(p for p in source.iterdir() if p.is_dir()):
        folder = target / known.show(run.name.encode()).decode()
        if folder.exists():
            raise BenchError(f"{folder.name} is here already")
        _copy(run, folder, known.show)
        done.append(folder)
    return done
