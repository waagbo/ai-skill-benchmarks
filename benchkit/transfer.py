"""Moves results between machines through the repository, without naming the models in it.

Every model name becomes a placeholder. The list of names stays outside the repository and travels another way.
With that list, unpacking gives back exactly the files that were packed."""

from __future__ import annotations

import gzip
import io
import json
import re
import tarfile
from pathlib import Path

from .config import BenchError

BLOB = rb"(?<![A-Za-z0-9+/=_-])[A-Za-z0-9+/=_-]{400,}+"  # a picture or a signature inside a log. A change would break it, and a word in it is chance
MODEL = re.compile(rb"claude-[a-z]+-\d[\w.-]*\w|(?:mistral|magistral|devstral|ministral|deepseek)-[a-z0-9][\w.-]*\w|\b(?:sonnet|opus|haiku|fable)\b(?:[ -]\d+(?:\.\d+)*)?", re.I)
PLACEHOLDER = re.compile(rb"@@model-\d+@@")
TEXT = re.compile(BLOB + rb"|(" + MODEL.pattern + rb")", re.I)
LEFT_BEHIND = {"transcript.jsonl", "workspace.tar.gz"}  # too large, and not needed for the report
TRANSCRIPT = "transcript.jsonl.gz"
# The first repeats every message in pieces, where no search finds a name. The second is about the limits of the account.
NOT_IN_A_PUBLIC_LOG = ("StreamEvent", "RateLimitEvent")
# An address starts after another character, or after an escaped one such as a line break, which has to stay whole.
ADDRESS = rb"(?:(?<![\\\w.+-])|(?<=\\[nrtbf])|(?<=\\u[0-9a-fA-F]{4}))[\w.+-]+@(?!(?:[\w-]+\.)*(?:example\.\w+|test)\b|anthropic\.com|github\.com)[A-Za-z][\w-]*(?:\.[\w-]+)*\.[a-z]{2,}"
SECRET = re.compile(rb"-----BEGIN [A-Z ]*PRIVATE KEY|\bsk-[A-Za-z0-9_-]{20,}|\bgh[pousr]_[A-Za-z0-9]{20,}|\bgithub_pat_\w{20,}|\bAKIA[0-9A-Z]{16}\b|\beyJ[\w-]{16,}\.eyJ[\w-]+|\bxox[bap]-[\w-]{10,}|\bAIza[\w-]{35}\b|\bnpm_\w{30,}|\b[Bb]earer [A-Za-z0-9._~+/-]{24,}")


class _Names:
    def __init__(self, names: dict[str, str] | None = None):
        self.placeholders = {original.encode(): key.encode() for key, original in (names or {}).items()}

    def hide(self, data: bytes) -> bytes:
        if PLACEHOLDER.search(data):
            raise BenchError("The results contain a text that looks like a placeholder")
        return TEXT.sub(lambda m: self.placeholders.setdefault(m[0], b"@@model-%d@@" % (len(self.placeholders) + 1)) if m[1] else m[0], data)

    def show(self, data: bytes) -> bytes:
        originals = {key: original for original, key in self.placeholders.items()}
        return PLACEHOLDER.sub(lambda m: originals[m[0]], data)

    @property
    def table(self) -> dict[str, str]:
        return {key.decode(): original.decode() for original, key in self.placeholders.items()}


def clean_log(data: bytes, private: list[str]) -> bytes:
    """A log that anyone may read. Without the private words, the addresses of people, and the entries in NOT_IN_A_PUBLIC_LOG. Stops at a secret."""
    lines = b"".join(line for line in data.splitlines(keepends=True) if json.loads(line)["type"] not in NOT_IN_A_PUBLIC_LOG)
    if found := SECRET.search(lines):
        raise BenchError(f"The log contains something that looks like a key or a token: '{found[0][:12].decode()}…'. Look at it before you publish anything")
    hidden = b"|".join([ADDRESS, *(rb"(?i:%s)" % re.escape(w.encode()) for w in private)])
    return re.sub(BLOB + rb"|(" + hidden + rb")", lambda m: b"[private]" if m[1] else m[0], lines)


def transcript(run: Path, private: list[str]) -> bytes | None:
    """What a run said and did, cleaned. None if this machine does not have it."""
    for name, read in (("transcript.jsonl", bytes), (TRANSCRIPT, gzip.decompress)):
        if (run / name).exists():
            return clean_log(read((run / name).read_bytes()), private)
    return None


def _convert(data: bytes, name: str, change) -> bytes:
    if name.endswith(".jsonl.gz"):
        return gzip.compress(change(gzip.decompress(data)), mtime=0)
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


def pack(runs: list[Path], target: Path, transcripts: bool = False, private: list[str] | None = None) -> dict[str, str]:
    """Copies runs without model names, or only their transcripts. Returns the names, by placeholder."""
    names = _Names()
    for run in runs:
        folder = target / names.hide(run.name.encode()).decode()
        if not transcripts:
            _copy(run, folder, names.hide)
        elif log := transcript(run, private or []):
            folder.mkdir(parents=True, exist_ok=True)
            (folder / TRANSCRIPT).write_bytes(gzip.compress(names.hide(log), mtime=0))
        else:
            raise BenchError(f"{run.name} has no transcript on this machine")
    return names.table


def unpack(source: Path, names: dict[str, str], target: Path) -> list[Path]:
    known = _Names(names)
    done = []
    for run in sorted(p for p in source.iterdir() if p.is_dir()):
        folder = target / known.show(run.name.encode()).decode()
        if any((folder / known.show(f.relative_to(run).as_posix().encode()).decode()).exists() for f in run.rglob("*") if f.is_file()):
            raise BenchError(f"{folder.name} is here already")
        _copy(run, folder, known.show)
        done.append(folder)
    return done
