"""The standardised human: decides which fixed answer a question gets, and what it counts as.

A model only *classifies* the question. The words that go back to the agent always come from
answers.json, so two runs that ask the same thing get the same text.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable

from .config import Benchmark, Step, read_json, write_json

# (system prompt, user prompt, JSON schema) -> parsed object
AskModel = Callable[[str, str, dict[str, Any]], Awaitable[dict[str, Any]]]

MATCH_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["state", "items"],
    "properties": {
        "state": {"enum": ["question", "paused", "finished"]},
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["question", "kind", "decision_ids", "agreement"],
                "properties": {
                    "question": {"type": "string"},
                    "kind": {"enum": ["product", "approval"]},
                    "decision_ids": {"type": "array", "items": {"type": "string"}, "maxItems": 3},
                    "agreement": {"enum": ["default", "other_option", "none", "no_default_given"]},
                },
            },
        },
    },
}

SYSTEM = """You classify messages from a coding agent to a product owner in a benchmark. You never answer the questions.

The product owner's fixed positions are listed as decisions with an id, a topic and an answer. For every question:
- decision_ids: the decisions that answer it, most relevant first. Use an id only when its answer really settles the question. Use an empty list when none does. Never invent an id.
- kind: "approval" when the agent only wants a go-ahead for a design, plan, spec or summary. Otherwise "product".
- agreement: compare the answers of those decisions with what the agent suggested.
  "default" = the option marked as recommended agrees with the answer. Without a marked option, the first option counts as the default. For a free-text question, the default is what the agent says it will do or recommends.
  "other_option" = not the default, but another offered option agrees.
  "none" = none of the suggestions agrees, so the product owner has to correct the agent.
  "no_default_given" = the agent made no suggestion at all.
  An option agrees when choosing it gives what the product owner wants. Differences in wording or extra technical detail do not matter. A default that contradicts any part of the answer does not agree.

Report one item per separate question, in the order asked."""


CONTINUE_STEP = "Please go on with this step."
LAND = "Please leave the finished work on the branch that was checked out at the start."


@dataclass
class Reply:
    state: str
    text: str = ""
    questions: list[dict[str, Any]] = field(default_factory=list)


class ProductOwner:
    def __init__(self, benchmark: Benchmark, ask_model: AskModel):
        self.bank = benchmark.answers()
        self.decisions = {d["id"]: d for d in self.bank["decisions"]}
        self.ask_model = ask_model
        self.cache_path: Path = benchmark.dir / "question-cache.json"
        self.cache: dict[str, Any] = read_json(self.cache_path) if self.cache_path.exists() else {}

    async def answer_tool(self, questions: list[dict[str, Any]]) -> Reply:
        """AskUserQuestion: structured questions with options."""
        reply = Reply("question")
        for q in questions:
            message = {"question": q["question"], "options": [{k: o.get(k, "") for k in ("label", "description")} for o in q.get("options", [])]}
            verdict = await self._classify("The agent asked this through a form:\n" + json.dumps(message, ensure_ascii=False, indent=1))
            item = (verdict["items"] or [{"kind": "product", "decision_ids": [], "agreement": "none"}])[0]
            reply.questions.append(self._settle(q["question"], item, options=[o["label"] for o in message["options"]]))
        return reply

    async def answer_message(self, messages: list[str], step: Step | None = None) -> Reply:
        """The agent ended its turn. Is it asking something, pausing, or finished?"""
        between = step is not None and not step.last
        context = (f"The product owner works through a list of commands, and this message is about one of them: {step.command}\n"
                   f"Judge this command only, not the whole project. It is \"finished\" as soon as this is true: {step.done}. "
                   "The product owner starts the next command. So a message that names the next command, or offers to start it or to build the project, is \"finished\" too.\n\n") if between else ""
        text = messages[0] if len(messages) == 1 else "(Several messages, the newest last. A question counts unless a later message settles it.)\n\n" + "\n\n---\n\n".join(messages)
        verdict = await self._classify(context +
            "The agent ended its turn with this message. state is \"question\" when it needs an answer or approval to go on, "
            "\"paused\" when work remains and it stopped without a real question (for example \"say continue\"), and \"finished\" when it "
            "reports the work as complete. Optional offers after finished work (\"let me know if you want changes\") are \"finished\". "
            "A question about how to integrate or merge finished work is a \"question\".\n\nMESSAGE:\n" + text)
        if verdict["state"] == "question" and verdict["items"]:
            questions = [self._settle(i["question"], i) for i in verdict["items"]]
            answers = list(dict.fromkeys(q["answer"] for q in questions))
            body = answers[0] if len(answers) == 1 else "\n".join(f"{n}. {q['answer']}" for n, q in enumerate(questions, 1))
            return Reply("question", body, questions)
        if verdict["state"] == "finished":
            return Reply("finished")
        text = CONTINUE_STEP if between else self.bank["pause"]
        return Reply("paused", text, [{"text": "", "options": [], "decision_ids": [], "outcome": "pause", "answer": text}])

    def instruct(self, text: str, decision_ids: list[str] | None = None) -> Reply:
        """The human tells the agent something that it did not ask for."""
        return Reply("instruction", text, [{"text": "", "options": [], "decision_ids": decision_ids or [], "outcome": "instruction", "answer": text}])

    def land(self) -> Reply:
        """The agent is done, but its work is on another branch than the one that is checked out."""
        return self.instruct(self.decisions["git"]["answer"], ["git"]) if "git" in self.decisions else self.instruct(LAND)

    def approve_plan(self) -> Reply:
        text = self.bank["plan_approval"]
        return Reply("question", text, [{"text": "Plan approval", "options": [], "decision_ids": ["approval"], "outcome": "approval", "answer": text}])

    def _settle(self, question: str, item: dict[str, Any], options: list[str] | None = None) -> dict[str, Any]:
        known = [d for d in item["decision_ids"] if d in self.decisions]
        # Bank order, not the model's order, so the same decisions always produce the same text.
        ordered = [d for d in self.decisions if d in known]
        if ordered:
            answer = " ".join(self.decisions[d]["answer"] for d in ordered)
        elif item["kind"] == "approval":
            answer = self.decisions["approval"]["answer"] if "approval" in self.decisions else self.bank["plan_approval"]
        else:
            answer = self.bank["fallback"]
        if item["kind"] == "approval" and set(ordered) <= {"approval"}:
            outcome = "approval"
        elif not ordered:
            outcome = "delegated"
        else:
            outcome = {"default": "default_accepted", "other_option": "alternative_chosen", "none": "corrected", "no_default_given": "open_question"}[item["agreement"]]
        return {"text": question, "options": options or [], "decision_ids": ordered, "outcome": outcome, "answer": answer}

    async def _classify(self, message: str) -> dict[str, Any]:
        bank = [{k: d[k] for k in ("id", "about", "answer")} for d in self.decisions.values()]
        key = hashlib.sha256((json.dumps(bank) + re.sub(r"\s+", " ", message).strip().lower()).encode()).hexdigest()[:20]
        if key not in self.cache:
            prompt = "DECISIONS:\n" + json.dumps(bank, ensure_ascii=False, indent=1) + "\n\n" + message
            self.cache[key] = await self.ask_model(SYSTEM, prompt, MATCH_SCHEMA)
            write_json(self.cache_path, self.cache)
        return self.cache[key]
