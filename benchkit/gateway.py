"""Lets Claude Code work with a model of Mistral's service, so that the same program, skill and human can be measured with it.

Claude Code sends its requests to this small server on the same machine. The server translates them, and the answers back. The key is
not in here either, see mistral.py. A request also carries details about the person who started the benchmark. They stay on this machine."""

from __future__ import annotations

import gzip
import json
import os
import re
import tempfile
import threading
import time
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from . import mistral
from .config import BenchError

OWN_SETTINGS = ("CLAUDE", "CCR", "ANTHROPIC", "SESSION_INGRESS")  # variables that tell Claude Code who is signed in and where
PERSONAL = re.compile(r"EMAIL|ACCOUNT|SESSION_ID|OWNER|ORGANIZATION|CONTAINER_ID|TOKEN")
EMPTY_ANSWERS = 3  # how often an answer without a word or a tool call is asked for again
# Claude Code asks again after 300 seconds without a sign of life. An error can only be reported well before the first one.
SILENCE, PING = 60, 15
HOST = "api.mistral.ai"


class Gateway:
    """Every request goes to one model at one effort level, whatever Claude Code or a skill asks for."""

    def __init__(self, service: dict[str, Any], effort: str | None):
        self.model, self.effort, self.price = service["model"], effort, service["price_per_million"]
        self.private = sorted({v for k, v in os.environ.items() if PERSONAL.search(k) and len(v) >= 8 and v != "proxy-injected" and "/" not in v}, key=len, reverse=True)
        self.calls: list[dict[str, Any]] = []
        self.session = 0  # the first call of this session
        self._said: dict[str, Any] = {}  # answers with thinking in them, in the words of the service
        self._lock = threading.Lock()
        self._exact: str | None = None

    def __enter__(self) -> "Gateway":
        known = next((m for m in mistral._call("/models")["data"] if m["id"] == self.model), None)
        if known is None:
            raise BenchError(f"Mistral has no model called {self.model}")
        self._exact, self.context = known.get("name") or self.model, known.get("max_context_length") or 200_000
        gateway = self

        class Handler(_Handler):
            owner = gateway

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *_: Any) -> None:
        self.server.shutdown()
        self.server.server_close()

    def environment(self) -> dict[str, str]:
        """For Claude Code. An empty value counts as not set, so nothing about the person who is signed in gets into a request."""
        return {k: "" for k in os.environ if k.startswith(OWN_SETTINGS)} | {
            "ANTHROPIC_BASE_URL": f"http://127.0.0.1:{self.server.server_port}", "ANTHROPIC_AUTH_TOKEN": "local", "CLAUDE_CONFIG_DIR": tempfile.mkdtemp(prefix="config-"),
            "CLAUDE_CODE_ENTRYPOINT": "sdk-py", "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1", "CLAUDE_CODE_ATTRIBUTION_HEADER": "0",
            "ENABLE_TOOL_SEARCH": "false",  # another service cannot load a tool in the middle of a conversation
            "CLAUDE_CODE_AUTO_COMPACT_WINDOW": str(min(self.context, 1_000_000)), "API_TIMEOUT_MS": "3600000"}

    # --- what it cost ------------------------------------------------------------------------

    def start_session(self) -> None:
        self.session = len(self.calls)

    def used(self, everything: bool = False) -> dict[str, Any]:
        """In the form in which the Agent SDK reports it: a total for the session, by model."""
        calls = self.calls if everything else self.calls[self.session:]
        usage: dict[str, Counter[str]] = {}
        for c in calls:
            usage.setdefault(c["model"], Counter()).update(c["tokens"])
        return {"cost_usd": round(sum(c["cost_usd"] for c in calls), 6), "model_usage": {m: {**u, "costUSD": round(sum(c["cost_usd"] for c in calls if c["model"] == m), 6)} for m, u in usage.items()}}

    # --- one request -------------------------------------------------------------------------

    def answer(self, asked: dict[str, Any]) -> dict[str, Any]:
        request, messages = self.translate(asked)
        started, content, message = time.monotonic(), [], {}
        for _ in range(EMPTY_ANSWERS):
            given = self._ask(request, messages)
            usage, message = given["usage"], given["choices"][0]["message"]
            known = min((usage.get("prompt_tokens_details") or {}).get("cached_tokens") or 0, usage["prompt_tokens"])
            model = self._exact if given["model"] == self.model else given["model"]
            tokens = {"inputTokens": usage["prompt_tokens"] - known, "outputTokens": usage["completion_tokens"], "cacheReadInputTokens": known, "cacheCreationInputTokens": 0}
            with self._lock:
                self.calls.append({"model": model, "tokens": tokens, "cost_usd": mistral._price(usage, self.price), "seconds": round(time.monotonic() - started, 1)})
            cut_off = given["choices"][0].get("finish_reason") in ("length", "model_length")
            if (content := self._content(message)) or cut_off:
                break
        return {"id": f"msg_{given.get('id') or len(self.calls)}", "type": "message", "role": "assistant", "model": model, "content": content,
                "stop_reason": "tool_use" if any(b["type"] == "tool_use" for b in content) else "max_tokens" if cut_off else "end_turn", "stop_sequence": None,
                "usage": {"input_tokens": tokens["inputTokens"], "cache_read_input_tokens": known, "cache_creation_input_tokens": 0, "output_tokens": tokens["outputTokens"]}}

    def _ask(self, request: dict[str, Any], messages: list[dict[str, Any]]) -> dict[str, Any]:
        """The service refuses the whole request if it cannot open one picture. The conversation would never go on."""
        try:
            return mistral._call("/chat/completions", {**request, "messages": messages})
        except BenchError as e:
            if "valid image" not in str(e):
                raise
            for m in messages:
                if isinstance(m["content"], list):
                    m["content"] = [{"type": "text", "text": "(a picture that cannot be shown)"} if c["type"] == "image_url" else c for c in m["content"]]
            return mistral._call("/chat/completions", {**request, "messages": messages})

    def _content(self, message: dict[str, Any]) -> list[dict[str, Any]]:
        """The answer in the form that Claude Code expects."""
        parts = message.get("content") or []
        parts = [{"type": "text", "text": parts}] if isinstance(parts, str) else parts
        thoughts = "".join(t.get("text", "") for p in parts if p["type"] == "thinking" for t in p["thinking"])
        text = "".join(p["text"] for p in parts if p["type"] == "text")
        blocks: list[dict[str, Any]] = [{"type": "text", "text": text}] if text.strip() else []
        for call in message.get("tool_calls") or []:
            blocks.append({"type": "tool_use", "id": call["id"], "name": call["function"]["name"], "input": call["function"]["arguments"]})
        if thoughts and blocks:
            with self._lock:
                signature = f"answer-{len(self._said) + 1}"
                self._said[signature] = message["content"]
            blocks.insert(0, {"type": "thinking", "thinking": thoughts, "signature": signature})
        return blocks

    # --- the conversation --------------------------------------------------------------------

    def hide(self, text: str) -> str:
        for secret in self.private:
            text = text.replace(secret, "[private]")
        return text

    def translate(self, asked: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        asked = json.loads(self.hide(json.dumps({k: asked.get(k) for k in ("system", "messages", "tools", "tool_choice", "stop_sequences", "output_config", "max_tokens")}, ensure_ascii=False)))
        system = asked["system"] or ""
        messages: list[dict[str, Any]] = [{"role": "system", "content": system if isinstance(system, str) else "\n\n".join(b["text"] for b in system)}]
        for m in asked["messages"]:
            blocks = [{"type": "text", "text": m["content"]}] if isinstance(m["content"], str) else m["content"]
            (self._assistant if m["role"] == "assistant" else self._user)(messages, blocks)
        tools = [{"type": "function", "function": {"name": t["name"], "description": t.get("description", ""), "parameters": {k: v for k, v in t["input_schema"].items() if k not in ("$schema", "$id")}}}
                 for t in asked["tools"] or [] if "input_schema" in t]
        choice = asked["tool_choice"] or {}
        form = (asked["output_config"] or {}).get("format") or {}
        first = next((m["content"] for m in messages if m["role"] == "user"), "")
        return {"model": self.model, "prompt_cache_key": f"{hash((messages[0]['content'], json.dumps(first)[:20_000])):x}",
                **({"reasoning_effort": self.effort} if self.effort else {}),
                **({"max_tokens": asked["max_tokens"]} if asked["max_tokens"] else {}),
                **({"tools": tools} if tools else {}),
                **({"tool_choice": {"type": "function", "function": {"name": choice["name"]}} if choice["type"] == "tool" else choice["type"]} if tools and choice.get("type") in ("any", "tool", "none") else {}),
                **({"stop": asked["stop_sequences"]} if asked["stop_sequences"] else {}),
                **({"response_format": {"type": "json_schema", "json_schema": {"name": "answer", "schema": form["schema"], "strict": True}}} if form.get("type") == "json_schema" else {})}, messages

    def _assistant(self, messages: list[dict[str, Any]], blocks: list[dict[str, Any]]) -> None:
        content: Any = next((self._said[b["signature"]] for b in blocks if b["type"] == "thinking" and b.get("signature") in self._said), None)
        if content is None:
            content = "\n\n".join(b["text"] for b in blocks if b["type"] == "text")
        calls = [{"id": b["id"], "type": "function", "function": {"name": b["name"], "arguments": json.dumps(b["input"], ensure_ascii=False)}} for b in blocks if b["type"] == "tool_use"]
        if content or calls:  # the service refuses a conversation with an empty answer in it
            messages.append({"role": "assistant", "content": content, **({"tool_calls": calls} if calls else {})})

    def _user(self, messages: list[dict[str, Any]], blocks: list[dict[str, Any]]) -> None:
        """The service allows no words of the user right after the result of a tool. They become a part of the last result."""
        words = [c for b in blocks if b["type"] != "tool_result" for c in _parts(b)]
        for b in blocks:
            if b["type"] == "tool_result":
                inside = b.get("content") or ""
                parts = [{"type": "text", "text": inside}] if isinstance(inside, str) else [c for i in inside for c in _parts(i)]
                messages.append({"role": "tool", "tool_call_id": b["tool_use_id"], "content": ([{"type": "text", "text": "Error:"}] if b.get("is_error") else []) + parts})
        if words and messages[-1]["role"] in ("tool", "user"):
            messages[-1]["content"] = messages[-1]["content"] + words
        elif words:
            messages.append({"role": "user", "content": words})


def _parts(block: dict[str, Any]) -> list[dict[str, Any]]:
    if block["type"] == "text":
        return [{"type": "text", "text": block["text"]}]
    if block["type"] == "image" and block["source"]["type"] == "base64":
        return [{"type": "image_url", "image_url": f"data:{block['source']['media_type']};base64,{block['source']['data']}"}]
    return [{"type": "text", "text": f"({block['type']}: cannot be shown)"}]


def events(message: dict[str, Any]) -> list[dict[str, Any]]:
    """A finished message as the stream that Claude Code asks for."""
    usage = message["usage"]
    out: list[dict[str, Any]] = [{"type": "message_start", "message": {**message, "content": [], "stop_reason": None, "usage": {**usage, "output_tokens": 0}}}]
    for n, b in enumerate(message["content"]):
        if b["type"] == "tool_use":
            given = b["input"] if isinstance(b["input"], str) else json.dumps(b["input"], ensure_ascii=False)
            start, deltas = {**b, "input": {}}, [{"type": "input_json_delta", "partial_json": given}]
        elif b["type"] == "thinking":
            start, deltas = {**b, "thinking": "", "signature": ""}, [{"type": "thinking_delta", "thinking": b["thinking"]}, {"type": "signature_delta", "signature": b["signature"]}]
        else:
            start, deltas = {**b, "text": ""}, [{"type": "text_delta", "text": b["text"]}]
        out += [{"type": "content_block_start", "index": n, "content_block": start}, *({"type": "content_block_delta", "index": n, "delta": d} for d in deltas), {"type": "content_block_stop", "index": n}]
    return [*out, {"type": "message_delta", "delta": {"stop_reason": message["stop_reason"], "stop_sequence": None}, "usage": usage}, {"type": "message_stop"}]


def _line(event: dict[str, Any]) -> bytes:
    return f"event: {event['type']}\ndata: {json.dumps(event, ensure_ascii=False)}\n\n".encode()


class _Handler(BaseHTTPRequestHandler):
    owner: Gateway
    protocol_version = "HTTP/1.1"

    def log_message(self, *_: Any) -> None:
        pass

    def _send(self, status: int, body: bytes, kind: str = "application/json") -> None:
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def do_GET(self) -> None:
        self._send(200, b"{}")

    do_HEAD = do_GET

    def do_POST(self) -> None:
        body = self.rfile.read(int(self.headers["Content-Length"]))
        if self.headers.get("Content-Encoding") == "gzip":
            body = gzip.decompress(body)
        if self.path.split("?")[0] != "/v1/messages":
            return self._fail(404, "not_found_error", "Only messages are available")
        asked = json.loads(body)
        done: dict[str, Any] = {}
        worker = threading.Thread(target=lambda: done.update(self._answer(asked)), daemon=True)
        worker.start()
        if not asked.get("stream"):
            worker.join()
            if "error" in done:
                return self._fail(*done["error"])
            for b in done["message"]["content"]:
                if b["type"] == "tool_use":
                    b["input"] = mistral._arguments(b["input"])
            return self._send(200, json.dumps(done["message"], ensure_ascii=False).encode())
        worker.join(SILENCE)
        if not worker.is_alive():
            return self._fail(*done["error"]) if "error" in done else self._send(200, b"".join(map(_line, events(done["message"]))), "text/event-stream")
        self.close_connection = True  # the length is not known yet
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Connection", "close")
        self.end_headers()
        while worker.is_alive():
            self.wfile.write(_line({"type": "ping"}))
            worker.join(PING)
        _, kind, text = done.get("error") or (None, None, None)
        self.wfile.write(b"".join(map(_line, events(done["message"]))) if kind is None else _line({"type": "error", "error": {"type": kind, "message": text}}))

    def _answer(self, asked: dict[str, Any]) -> dict[str, Any]:
        """The message, or the error with its status, kind and text."""
        try:
            return {"message": self.owner.answer(asked)}
        except BenchError as e:
            late = re.search(r"answered (\d+)", str(e))
            if "context" in str(e) or "too long" in str(e) or "too large" in str(e):
                return {"error": (400, "invalid_request_error", "prompt is too long")}  # these words make Claude Code sum up the conversation
            refused = late and int(late[1]) < 500 and late[1] not in ("408", "429")
            return {"error": (*((400, "invalid_request_error") if refused else (529, "overloaded_error")), str(e)[:500])}  # after 529 Claude Code tries again
        except Exception as e:  # noqa: BLE001 - otherwise Claude Code waits for an answer that never comes
            return {"error": (400, "invalid_request_error", f"The gateway failed: {type(e).__name__}: {e}")}

    def _fail(self, status: int, kind: str, text: str) -> None:
        self._send(status, json.dumps({"type": "error", "error": {"type": kind, "message": text}}).encode())
