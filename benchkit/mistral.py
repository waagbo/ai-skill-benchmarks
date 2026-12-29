"""A reviewer from Mistral. It gets the same instructions, the same folder and the same three read-only tools as the others.

There is no key in here. The network proxy of the environment adds it to the requests, so no program can read it."""

from __future__ import annotations

import base64
import json
import mimetypes
import re
import subprocess
import time
import urllib.error
import urllib.request
from collections import Counter
from itertools import takewhile
from pathlib import Path
from typing import Any

import jsonschema

from .blind import unanswered
from .config import BenchError

API = "https://api.mistral.ai/v1"
TURNS, TRIES = 150, 7
LINES, LETTERS = 2000, 60_000
FINISH = "SubmitReview"


def _tool(name: str, description: str, parameters: dict[str, Any]) -> dict[str, Any]:
    return {"type": "function", "function": {"name": name, "description": description, "parameters": parameters}}


def _fields(required: list[str], **fields: tuple[str, str]) -> dict[str, Any]:
    return {"type": "object", "required": required, "properties": {k: {"type": t, "description": d} for k, (t, d) in fields.items()}}


TOOLS = [
    _tool("Read", f"Reads a file, with line numbers, at most {LINES} lines at a time. Shows a picture as a picture.",
          _fields(["file_path"], file_path=("string", "Path in the folder"), offset=("integer", "First line, from 1"), limit=("integer", "Number of lines"))),
    _tool("Grep", "Searches the content of the files with a regular expression. Returns file:line:text.",
          _fields(["pattern"], pattern=("string", "Regular expression"), path=("string", "File or folder to search (default: everything)"), glob=("string", "Only files with such a name, for example *.cs"))),
    _tool("Glob", "Lists the files whose path matches a pattern, for example submission/**/*.cs.", _fields(["pattern"], pattern=("string", "Pattern"))),
]


def review(bundle: Path, prompt: str, task: str, schema: dict[str, Any], config: dict[str, Any]) -> dict[str, Any]:
    """One review. The model can look at the files in the folder and hand in the review. It can do nothing else."""
    started, spent = time.monotonic(), 0.0
    models: Counter[str] = Counter()
    messages: list[dict[str, Any]] = [{"role": "system", "content": prompt}, {"role": "user", "content": f"{task} Look at the files with the tools, then hand in the review with {FINISH}."}]
    request = {"model": config["model"], "tools": [*TOOLS, _tool(FINISH, "Hands in the finished review. Call it once, at the end.", schema)],
               "reasoning_effort": config["effort"], "prompt_cache_key": bundle.name + str(id(messages))}
    exact = _exact_name(config["model"])
    for _ in range(TURNS):
        answer = _answer(request, messages)
        models[exact if answer["model"] == config["model"] else answer["model"]] += 1
        spent += _price(answer["usage"], config["price_per_million"])
        message = answer["choices"][0]["message"]
        calls = message.get("tool_calls") or []
        if calls or message.get("content"):  # the service refuses a conversation with an empty answer in it
            messages.append(message)
        if not calls:
            messages.append({"role": "user", "content": f"Go on, and hand in the review with {FINISH} when it is ready."})
        for call in calls:
            name, given = call["function"]["name"], _arguments(call["function"]["arguments"])
            if name == FINISH:
                if not (problem := invalid(given, schema) or unanswered(bundle / "evidence", given)):
                    return {"requested_model": config["model"], "requested_effort": config["effort"], "observed": {"models": dict(models), "efforts": {config["effort"]: sum(models.values())}},
                            "cost_usd": round(spent, 6), "seconds": round(time.monotonic() - started), **given}
                result: Any = f"Not accepted. Correct this and hand in the complete review again: {problem}"
            else:
                result = use(bundle, name, given)
            messages.append({"role": "tool", "tool_call_id": call["id"], "name": name, "content": result})
        if spent > config["max_budget_usd"]:
            raise BenchError(f"The review cost more than ${config['max_budget_usd']}")
    raise BenchError(f"No review after {TURNS} turns")


def _exact_name(alias: str) -> str:
    """The version that an alias stands for today. The answers only repeat the alias, and that can mean another version tomorrow."""
    try:
        return next((m["name"] for m in _call("/models")["data"] if m["id"] == alias and m.get("name")), alias)
    except (BenchError, KeyError, TypeError):
        return alias


def _answer(request: dict[str, Any], messages: list[dict[str, Any]]) -> dict[str, Any]:
    """The service refuses the whole request if it cannot open one picture. Then the model hears that, and the review goes on."""
    try:
        return _call("/chat/completions", {**request, "messages": messages})
    except BenchError as e:
        shown = [m for m in takewhile(lambda m: m["role"] == "tool", reversed(messages)) if isinstance(m["content"], list)]
        if "valid image" not in str(e) or not shown:
            raise
        for message in shown:
            message["content"] = "Not shown. A picture you just asked for cannot be opened. Read them one at a time; one that fails alone is broken."
        return _call("/chat/completions", {**request, "messages": messages})


def invalid(given: Any, schema: dict[str, Any]) -> str:
    errors = sorted(jsonschema.Draft202012Validator(schema).iter_errors(given), key=lambda e: list(map(str, e.path)))
    return "; ".join(f"{'/'.join(map(str, e.path)) or 'review'}: {e.message[:200]}" for e in errors[:8])


def use(bundle: Path, name: str, given: Any) -> str | list[dict[str, Any]]:
    """A mistake of the model is an answer to the model, not a reason to stop."""
    try:
        if name == "Read":
            return _read(_inside(bundle, given["file_path"]), int(given.get("offset") or 1), int(given.get("limit") or LINES))
        if name == "Grep":
            return _grep(bundle, given["pattern"], _inside(bundle, given.get("path") or "."), given.get("glob"))
        if name == "Glob":
            found = sorted(p.relative_to(bundle).as_posix() for p in bundle.glob(given["pattern"].removeprefix(f"{bundle}/")) if p.is_file() and p.resolve().is_relative_to(bundle.resolve()))
            return _short("\n".join(found)) or "No files"
        return f"There is no tool {name}"
    except (KeyError, TypeError, ValueError, AttributeError, NotImplementedError, OSError, subprocess.TimeoutExpired) as e:
        return f"Error: {type(e).__name__}: {e}"


def _inside(bundle: Path, path: str) -> Path:
    found = (bundle / path).resolve()
    if not found.is_relative_to(bundle.resolve()):
        raise ValueError("Only the files in this folder belong to the review")
    return found


def _read(file: Path, offset: int, limit: int) -> str | list[dict[str, Any]]:
    kind = mimetypes.guess_type(file.name)[0] or ""
    if kind in ("image/png", "image/jpeg", "image/webp", "image/gif"):
        return [{"type": "text", "text": file.name}, {"type": "image_url", "image_url": f"data:{kind};base64,{base64.b64encode(file.read_bytes()).decode()}"}]
    lines = file.read_text(encoding="utf-8", errors="replace").splitlines()
    chosen = lines[max(offset, 1) - 1:][:limit]
    more = f"\n({len(lines)} lines in all)" if len(chosen) < len(lines) else ""
    return _short("\n".join(f"{n}\t{line}" for n, line in enumerate(chosen, max(offset, 1)))) + more or "The file is empty"


def _grep(bundle: Path, pattern: str, path: Path, glob: str | None) -> str:
    only = [f"--include={glob}"] if glob else []
    result = subprocess.run(["grep", "-rnIHP", *only, "-e", pattern, "--", path.relative_to(bundle.resolve()).as_posix()], cwd=bundle, capture_output=True, text=True, errors="replace", timeout=30)
    return _short(re.sub(r"(?m)^\./", "", result.stdout)) or result.stderr[:500] or "Nothing found"


def _short(text: str) -> str:
    return text if len(text) <= LETTERS else text[:LETTERS] + "\n(cut off here, ask for a smaller part)"


def _arguments(given: Any) -> Any:
    try:
        return json.loads(given) if isinstance(given, str) else given
    except ValueError:
        return {}


def _price(usage: dict[str, Any], price: dict[str, float]) -> float:
    known = (usage.get("prompt_tokens_details") or {}).get("cached_tokens") or 0
    return ((usage["prompt_tokens"] - known) * price["input"] + known * price["cached_input"] + usage["completion_tokens"] * price["output"]) / 1e6


def _call(path: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
    request = urllib.request.Request(API + path, json.dumps(body).encode() if body else None, {"Content-Type": "application/json", "Authorization": "Bearer added-by-the-proxy"})
    for attempt in range(TRIES):
        try:
            with urllib.request.urlopen(request, timeout=600) as answer:
                return json.load(answer)
        except urllib.error.HTTPError as e:
            text = e.read().decode(errors="replace")[:600]
            if (e.code not in (408, 429) and e.code < 500) or attempt == TRIES - 1:
                hint = {401: "There is no valid key for api.mistral.ai in this environment. ", 402: "The spending limit of the account is reached. "}.get(e.code, "")
                raise BenchError(f"{hint}Mistral answered {e.code}: {text}") from e
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            if attempt == TRIES - 1 or "403" in str(e):
                raise BenchError(f"Mistral cannot be reached: {e}") from e
        time.sleep(2 ** attempt * 2)
    raise AssertionError("unreachable")
