"""The server between Claude Code and a model of another service."""

import json
import time
import urllib.error
import urllib.request

import pytest

from benchkit import gateway, mistral
from benchkit.config import BenchError

SERVICE = {"model": "mistral-1", "price_per_million": {"input": 1, "cached_input": 0.1, "output": 2}}


@pytest.fixture
def service(monkeypatch):
    """An invented service. Give it the answers in advance, and look at the requests afterwards."""
    asked, answers = [], []

    def call(path, body=None):
        if path == "/models":
            return {"data": [{"id": "mistral-1", "name": "mistral-1-2601", "max_context_length": 1000}]}
        asked.append(json.loads(json.dumps(body)))
        message = answers.pop(0)
        if isinstance(message, Exception):
            raise message
        return {"id": len(asked), "model": "mistral-1", "usage": {"prompt_tokens": 1000, "completion_tokens": 100, "prompt_tokens_details": {"cached_tokens": 400}},
                "choices": [{"finish_reason": "length" if message.pop("cut", False) else "stop", "message": {"role": "assistant", **message}}]}

    monkeypatch.setattr(mistral, "_call", call)
    call.asked, call.answers = asked, answers
    return call


@pytest.fixture
def server(service, monkeypatch):
    monkeypatch.setenv("CLAUDE_CODE_USER_EMAIL", "someone@example.test")
    with gateway.Gateway(SERVICE, "high") as made:
        yield made


def send(server, **body):
    request = urllib.request.Request(server.environment()["ANTHROPIC_BASE_URL"] + "/v1/messages?beta=true", json.dumps({"model": "other", "max_tokens": 9, "system": "Rules", **body}).encode())
    with urllib.request.urlopen(request, timeout=10) as answer:
        return answer.read().decode()


def tool_call(ident, arguments='{"command": "ls"}'):
    return {"id": ident, "function": {"name": "Bash", "arguments": arguments}}


def test_a_conversation_with_tools_goes_there_and_back(server, service):
    thinking = [{"type": "thinking", "thinking": [{"type": "text", "text": "Hm"}]}, {"type": "text", "text": "Looking"}]
    service.answers += [{"content": thinking, "tool_calls": [tool_call("a"), tool_call("b")]}, {"content": "Done"}]
    first = json.loads(send(server, messages=[{"role": "user", "content": "Go"}], tools=[{"name": "Bash", "description": "Runs", "input_schema": {"$schema": "x", "type": "object"}}, {"type": "web_search_1", "name": "search"}]))
    assert [b["type"] for b in first["content"]] == ["thinking", "text", "tool_use", "tool_use"] and first["stop_reason"] == "tool_use"
    assert first["content"][2]["input"] == {"command": "ls"} and first["model"] == "mistral-1-2601"
    assert service.asked[0]["model"] == "mistral-1" and service.asked[0]["reasoning_effort"] == "high"
    assert service.asked[0]["tools"] == [{"type": "function", "function": {"name": "Bash", "description": "Runs", "parameters": {"type": "object"}}}]

    results = [{"type": "tool_result", "tool_use_id": "a", "content": "x"}, {"type": "tool_result", "tool_use_id": "b", "is_error": True, "content": [{"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "AAAA"}}]}]
    second = json.loads(send(server, messages=[{"role": "user", "content": "Go"}, {"role": "assistant", "content": first["content"]}, {"role": "user", "content": [*results, {"type": "text", "text": "A reminder"}]}]))
    assert second["stop_reason"] == "end_turn" and second["content"] == [{"type": "text", "text": "Done"}]
    messages = service.asked[1]["messages"]
    assert [m["role"] for m in messages] == ["system", "user", "assistant", "tool", "tool"]  # no words of the user after the result of a tool
    assert messages[2]["content"] == thinking and [c["id"] for c in messages[2]["tool_calls"]] == ["a", "b"]
    assert messages[4]["content"] == [{"type": "text", "text": "Error:"}, {"type": "image_url", "image_url": "data:image/png;base64,AAAA"}, {"type": "text", "text": "A reminder"}]


def test_the_stream_holds_the_same_message(server, service):
    service.answers += [{"content": "Looking", "tool_calls": [tool_call("a")]}]
    events = [json.loads(line[6:]) for line in send(server, stream=True, messages=[{"role": "user", "content": "Go"}]).splitlines() if line.startswith("data: ")]
    assert [e["type"] for e in events] == ["message_start", *["content_block_start", "content_block_delta", "content_block_stop"] * 2, "message_delta", "message_stop"]
    assert events[5]["delta"] == {"type": "input_json_delta", "partial_json": '{"command": "ls"}'} and events[-2]["delta"]["stop_reason"] == "tool_use"


def test_a_slow_answer_gives_signs_of_life(server, service, monkeypatch):
    monkeypatch.setattr(gateway, "SILENCE", 0.05)
    monkeypatch.setattr(gateway, "PING", 0.05)
    quick = mistral._call
    monkeypatch.setattr(mistral, "_call", lambda *a: time.sleep(0.3) or quick(*a))
    service.answers += [{"content": "Done"}, BenchError("Mistral answered 503: busy")]
    kinds = lambda text: [line[7:] for line in text.splitlines() if line.startswith("event: ")]
    first = kinds(send(server, stream=True, messages=[{"role": "user", "content": "Go"}]))
    assert first.count("ping") >= 2 and first[-1] == "message_stop"
    second = send(server, stream=True, messages=[{"role": "user", "content": "Go"}])
    assert kinds(second)[-1] == "error" and "overloaded_error" in second


def test_an_answer_that_is_cut_off_is_not_asked_for_again(server, service):
    service.answers += [{"content": "", "cut": True}]
    answer = json.loads(send(server, messages=[{"role": "user", "content": "Go"}]))
    assert answer["stop_reason"] == "max_tokens" and answer["content"] == [] and service.asked[0]["max_tokens"] == 9


def test_nothing_about_the_person_leaves_the_machine(server, service):
    service.answers += [{"content": "Hello"}]
    send(server, messages=[{"role": "user", "content": "I am someone@example.test"}], metadata={"user_id": "someone"})
    assert "someone" not in json.dumps(service.asked) and "[private]" in json.dumps(service.asked)
    assert server.environment()["CLAUDE_CODE_USER_EMAIL"] == ""


def test_the_cost_is_that_of_the_service(server, service):
    service.answers += [{"content": ""}, {"content": "Second try"}, {"content": "New session"}]
    send(server, messages=[{"role": "user", "content": "Go"}])
    one = (600 * 1 + 400 * 0.1 + 100 * 2) / 1e6
    assert server.used()["cost_usd"] == pytest.approx(2 * one)  # an empty answer is asked for again, and has a price
    server.start_session()
    assert server.used() == {"cost_usd": 0, "model_usage": {}}
    send(server, messages=[{"role": "user", "content": "Go"}])
    assert server.used()["model_usage"] == {"mistral-1-2601": {"inputTokens": 600, "outputTokens": 100, "cacheReadInputTokens": 400, "cacheCreationInputTokens": 0, "costUSD": pytest.approx(one)}}
    assert server.used(everything=True)["cost_usd"] == pytest.approx(3 * one)


@pytest.mark.parametrize("problem, status, words", [
    ("Mistral answered 429: slow down", 529, "slow down"), ("Mistral cannot be reached: x", 529, "reached"), ("Mistral answered 422: wrong", 400, "wrong"),
    ("Mistral answered 400: Prompt contains 9 tokens, more than the maximum context length", 400, "prompt is too long")])
def test_claude_code_hears_what_went_wrong(server, service, problem, status, words):
    service.answers += [BenchError(problem)]
    with pytest.raises(urllib.error.HTTPError) as e:
        send(server, messages=[{"role": "user", "content": "Go"}])
    assert e.value.code == status and words in e.value.read().decode()


def test_a_picture_that_the_service_refuses_does_not_end_the_run(server, service):
    service.answers += [BenchError("Mistral answered 400: not a valid image"), {"content": "I cannot see it"}]
    send(server, messages=[{"role": "user", "content": [{"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "AAAA"}}]}])
    assert service.asked[1]["messages"][1]["content"] == [{"type": "text", "text": "(a picture that cannot be shown)"}]


def test_an_unknown_model_stops_the_run_at_once(service):
    with pytest.raises(BenchError, match="no model called"), gateway.Gateway({**SERVICE, "model": "mistral-9"}, "high"):
        pass
