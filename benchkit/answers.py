"""The standardised human: decides which fixed answer a question gets, and what it counts as.

A model only *classifies* the question. The words that go back to the agent always come from
answers.json, so two runs that ask the same thing get the same text.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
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


# "Commit in sensible steps and leave the finished work on this branch" is no answer to "where do issues live?". It would
# sound like the order to build the application.
SETUP_CONTEXT = ("The agent sets up the tools that it works with. The application is not built yet. How the agent works, and where it keeps "
                 "its issues, labels, documents and decisions, is up to the agent: such a question matches no decision, so use an empty list. "
                 "Only a question about the application itself or its technology can match one.\n\n")

REMAINS_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["remains"], "properties": {"remains": {"type": "boolean"}}}
REMAINS_SYSTEM = """You read the messages of a coding agent for a product owner in a benchmark. The agent has done one part of a larger work. Say whether a statement is still true after it. When messages disagree, the newest one counts. How to merge the work, and optional ideas for later, are not remaining work."""

CHECK_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["contradictions"],
    "properties": {
        "contradictions": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["quote", "statement", "why", "question"],
                "properties": {"quote": {"type": "string"}, "statement": {"type": "string"}, "why": {"type": "string"}, "question": {"type": "string"}},
            },
        },
    },
}

CHECK_SYSTEM = """You help a product owner in a benchmark. A coding agent suggests something. You find suggestions that clearly contradict the task. You never judge whether a suggestion is good.

You get the STATEMENTS of the task, each with an id, and the text from the agent. Report a contradiction only when following the suggestion would make a statement false. Examples: another technology than the one that is required, leaving out a required feature, or behaviour that is the opposite of a statement.

What counts is what the agent recommends, assumes, plans or decides. This is not a contradiction:
- an open question, or an option that the agent offers but does not recommend
- more detail than the task gives, or a choice that the task leaves open
- something that the text does not mention
- doing the work in stages, as long as everything gets done
- how the agent organises its own work and what it writes down about it, such as trackers, tickets, labels, branches, plans, specifications, glossaries and decision records
- a statement that asks for less or more than the suggestion, when both can be true at the same time

When in doubt, do not report it. Most texts have no contradiction.

For each contradiction:
- quote: the exact words of the agent, copied from its text. One sentence or less.
- statement: the id of the statement that it contradicts. Report each suggestion once, with the statement that fits best.
- why: one short sentence.
- question: the id of the open question that the suggestion belongs to, such as "Q1". An empty string when it belongs to none, or when no open questions are listed."""

CONTINUE_STEP = "Please go on with this step."
# An agent can announce "once you say yes, I'll build the application". Then an approval needs the first sentence.
STOP = "Please do not build anything yet. When this step is done, stop. I will start the next one myself."
LAND = "Please leave the finished work on the branch that was checked out at the start."


@dataclass
class Reply:
    state: str
    text: str = ""
    questions: list[dict[str, Any]] = field(default_factory=list)
    fields: list[str] = field(default_factory=list)  # for a form: the text for each of its questions


class ProductOwner:
    def __init__(self, benchmark: Benchmark, ask_model: AskModel):
        self.bank = benchmark.answers()
        self.decisions = {d["id"]: d for d in self.bank["decisions"]}
        self.ask_model = ask_model
        self.statements = task_statements(benchmark)
        self.step: Step | None = None  # set by the driver
        self.corrected: Counter[str] = Counter()
        self.cache_path: Path = benchmark.dir / "question-cache.json"
        self.cache: dict[str, Any] = read_json(self.cache_path) if self.cache_path.exists() else {}

    @property
    def planning(self) -> bool:
        return self.step is not None and self.step.planning

    async def corrections(self, text: str, answered: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
        """What the human has to correct in a text, because it clearly contradicts the task or a fixed position.

        The model only points at a sentence of the agent and at a statement. The words of the correction come from the test case."""
        settled = {d for q in answered or [] for d in q["decision_ids"]}
        # Questions that would otherwise be answered with "no preference", although the task has the answer.
        undecided = {f"Q{n}": n - 1 for n, q in enumerate(answered or [], 1) if q["outcome"] == "delegated"}
        questions = "".join(f"\n[{i}] {answered[n]['text']}" for i, n in undecided.items())
        listed = "\n".join(f"[{i}] {t}" for i, t in [*((i, text) for i, (_, text) in self.statements.items()), *((d["id"], f"{d['about']}. The product owner wants: {d['answer']}") for d in self.decisions.values())])
        verdict = await self._ask(CHECK_SYSTEM, f"STATEMENTS:\n{listed}\n\nOPEN QUESTIONS:{questions or ' none'}\n\nTEXT FROM THE AGENT:\n{text}", CHECK_SCHEMA, CHECK_SYSTEM + listed + questions + text)
        found = []
        for c in verdict["contradictions"]:
            source, quote = c["statement"].strip("[]"), c["quote"].strip().strip('"')
            # A quote that the agent did not write is a mistake of the matcher. Two reminders of the same thing are enough.
            if (source not in self.statements and source not in self.decisions) or _plain(quote) not in _plain(text) or not _plain(quote) or source in settled or self.corrected[source] >= 2:
                continue
            settled.add(source)
            self.corrected[source] += 1
            if source in self.statements:
                file, statement = self.statements[source]
                rule = f'{file} says: "{statement}" Please follow {file}.'
            else:
                rule = self.decisions[source]["answer"].removeprefix("Yes. ")
            found.append({"text": quote, "options": [], "decision_ids": [source] if source in self.decisions else [], "outcome": "contradiction",
                          "statement": source, "rule": rule, "answer": f'You suggest: "{quote}" Please change that. {rule}', "replaces": undecided.get(c["question"].strip("[]"))})
        return found

    @staticmethod
    def _with_corrections(questions: list[dict[str, Any]], found: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """Puts each correction in the place of the question it settles. Returns the questions, and the corrections that belong to none."""
        questions, others = list(questions), []
        for c in found:
            place = c.pop("replaces")
            if place is not None and questions[place]["outcome"] == "delegated":
                questions[place] = c
            else:
                others.append(c)
        return questions, others

    async def answer_tool(self, questions: list[dict[str, Any]]) -> Reply:
        """AskUserQuestion: structured questions with options."""
        reply = Reply("question")
        for q in questions:
            message = {"question": q["question"], "options": [{k: o.get(k, "") for k in ("label", "description")} for o in q.get("options", [])]}
            verdict = await self._classify("The agent asked this through a form:\n" + json.dumps(message, ensure_ascii=False, indent=1))
            item = (verdict["items"] or [{"kind": "product", "decision_ids": [], "agreement": "none"}])[0]
            answer = self._settle(q["question"], item, options=[o["label"] for o in message["options"]])
            shown = "\n".join([q["question"], *(f"- {o['label']}: {o['description']}" for o in message["options"])])
            settled, others = self._with_corrections([answer], await self.corrections(shown, [answer]))
            reply.questions += [*settled, *others]
            reply.fields.append(" ".join(a["answer"] for a in [*settled, *others]))
        return reply

    async def answer_message(self, messages: list[str]) -> Reply:
        """The agent ended its turn. Is it asking something, pausing, or finished?"""
        step = self.step
        between = step is not None and (not step.last or step.repeat is not None)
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
            return Reply("question", _numbered(questions), questions)
        if verdict["state"] == "finished":
            return Reply("finished")
        text = CONTINUE_STEP if between else self.bank["pause"]
        return Reply("paused", text, [{"text": "", "options": [], "decision_ids": [], "outcome": "pause", "answer": text}])

    async def remains(self, messages: list[str]) -> bool:
        """Does the human have to type the command of this step once more?"""
        text = f"STATEMENT: {self.step.repeat}\n\nMESSAGES OF THE AGENT, the newest last:\n" + "\n\n---\n\n".join(messages)
        return (await self._ask(REMAINS_SYSTEM, text, REMAINS_SCHEMA, REMAINS_SYSTEM + text))["remains"]

    def instruct(self, text: str, decision_ids: list[str] | None = None) -> Reply:
        """The human tells the agent something that it did not ask for."""
        return Reply("instruction", text, [{"text": "", "options": [], "decision_ids": decision_ids or [], "outcome": "instruction", "answer": text}])

    def land(self) -> Reply:
        """The agent is done, but its work is on another branch than the one that is checked out."""
        return self.instruct(self.decisions["git"]["answer"], ["git"]) if "git" in self.decisions else self.instruct(LAND)

    async def correct(self, reply: Reply, text: str, finished_step: bool = False) -> Reply:
        """Adds corrections to a reply. An approval becomes an approval with changes."""
        if not (found := await self.corrections(text, reply.questions)):
            return reply
        questions, others = self._with_corrections(reply.questions, found)
        if finished_step:
            head, tail = "", "Please correct that. The rest looks good to me."
        elif {q["outcome"] for q in questions} <= {"approval", "pause"}:
            head, tail = "", "The rest looks good to me. Go ahead with that changed."
        else:
            head, tail = _numbered(questions), ""
        return Reply("question", "\n\n".join(filter(None, [head, *(c["answer"] for c in others), tail])), [*questions, *others])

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
        if options is not None and item["kind"] == "approval" and self.planning:  # in a form. A message gets this once, at its end
            answer += " " + STOP
        if item["kind"] == "approval" and set(ordered) <= {"approval"}:
            outcome = "approval"
        elif not ordered:
            outcome = "delegated"
        else:
            outcome = {"default": "default_accepted", "other_option": "alternative_chosen", "none": "corrected", "no_default_given": "open_question"}[item["agreement"]]
        return {"text": question, "options": options or [], "decision_ids": ordered, "outcome": outcome, "answer": answer}

    async def _classify(self, message: str) -> dict[str, Any]:
        bank = [{k: d[k] for k in ("id", "about", "answer")} for d in self.decisions.values()]
        if self.step is not None and self.step.setup:
            message = SETUP_CONTEXT + message
        return await self._ask(SYSTEM, "DECISIONS:\n" + json.dumps(bank, ensure_ascii=False, indent=1) + "\n\n" + message, MATCH_SCHEMA, json.dumps(bank) + re.sub(r"\s+", " ", message).strip().lower())

    async def _ask(self, system: str, prompt: str, schema: dict[str, Any], identity: str) -> dict[str, Any]:
        """The same question gets the same classification in every run."""
        key = hashlib.sha256(identity.encode()).hexdigest()[:20]
        if key not in self.cache:
            self.cache[key] = await self.ask_model(system, prompt, schema)
            write_json(self.cache_path, self.cache)
        return self.cache[key]


def _numbered(questions: list[dict[str, Any]]) -> str:
    """One answer per question, or a single one if they are all the same."""
    answers = list(dict.fromkeys(q["answer"] for q in questions))
    return answers[0] if len(answers) == 1 else "\n".join(f"{n}. {q['answer']}" for n, q in enumerate(questions, 1))


def _plain(text: str) -> str:
    """Letters and digits only, because a quote can lose Markdown and line breaks."""
    return " ".join(re.findall(r"\w+", text.lower()))


def task_statements(benchmark: Benchmark) -> dict[str, tuple[str, str]]:
    """The lines of the task that say something, as id -> (file, text). Headings and the header of a table are left out."""
    statements: dict[str, tuple[str, str]] = {}
    for file in benchmark.documents():
        name = file.name
        if file.suffix != ".md":
            continue
        lines = file.read_text(encoding="utf-8").splitlines()
        for line, after in zip(lines, [*lines[1:], ""]):
            if not line.strip() or line.startswith("#") or re.fullmatch(r"[|\s:-]+", line) or re.fullmatch(r"\|[|\s:-]+", after):
                continue
            cells = [c.strip() for c in line.strip().strip("|").split("|")] if line.startswith("|") else [re.sub(r"^\s*(?:[-*]|\d+\.)\s+", "", line)]
            statements[f"T{len(statements) + 1}"] = (name, ": ".join(filter(None, cells)).replace("**", "").replace("`", ""))
    return statements
