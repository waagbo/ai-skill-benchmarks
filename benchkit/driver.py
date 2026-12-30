"""Runs one candidate on one benchmark and logs everything with a clock that the agent does not control."""

from __future__ import annotations

import asyncio
import json
import re
import shutil
import subprocess
import tarfile
import tempfile
import time
from contextlib import nullcontext
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from claude_agent_sdk import (
    TERMINAL_TASK_STATUSES, AssistantMessage, ClaudeAgentOptions, ClaudeSDKClient, HookMatcher, PermissionResultAllow, PermissionResultDeny, ResultMessage,
    SystemMessage, TaskNotificationMessage, TaskStartedMessage, TaskUpdatedMessage, TextBlock, ToolResultBlock,
    ToolUseBlock, UserMessage, query,
)

from .accept import aspire_cleanup
from .answers import STOP, ProductOwner, Reply
from .config import MAX_MESSAGE_BYTES, RESULTS, ROOT, BenchError, Benchmark, Candidate, Step, archive, harness_config, tree_hash, write_json
from .gateway import HOST, Gateway
from .metrics import categorise_tool, compute, cost, count_words

HUMAN_TOOLS = {"AskUserQuestion", "ExitPlanMode"}
SOURCE = (".cs", ".razor", ".csproj")
MUCH_SOURCE = 5  # files. A single one can be a prototype or an example
# How long the human waits for work in the background before saying something. A shell command can be a server that never ends.
BACKGROUND_WAIT_SECONDS = {"local_bash": 600, "local_agent": 3600}
MARKDOWN_PATH = re.compile(r"[\w./-]+\.md\b")


class LimitReached(Exception):
    pass


class NoResult(RuntimeError):
    pass


class RanAhead(RuntimeError):
    """The agent does the work during a planning step. Then the later commands of the workflow would be meaningless.
    Recorded as an error, because the cause can be an answer of the human that sounded like the order to build."""


class EventLog:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.file = path.open("w", encoding="utf-8")
        self.start = time.monotonic()
        self.events: list[dict[str, Any]] = []

    def now(self) -> float:
        return round(time.monotonic() - self.start, 3)

    def add(self, type: str, at: float | None = None, **data: Any) -> None:
        event = {"t": self.now() if at is None else at, "type": type, **data}
        self.events.append(event)
        self.file.write(json.dumps(event, ensure_ascii=False) + "\n")
        self.file.flush()

    def close(self) -> None:
        self.file.close()


async def ask_structured(system: str, prompt: str, schema: dict[str, Any], model: str, effort: str) -> tuple[dict[str, Any], float]:
    """One isolated model call without tools, project settings or memory. Returns the object and its cost."""
    with tempfile.TemporaryDirectory(prefix="bench-") as empty:
        options = ClaudeAgentOptions(
            model=model, effort=effort, system_prompt=system, tools=[], setting_sources=[], cwd=empty, max_turns=4,
            output_format={"type": "json_schema", "schema": schema})
        async for message in query(prompt=prompt, options=options):
            if isinstance(message, ResultMessage):
                if message.structured_output is None:
                    raise BenchError(f"The model returned no structured answer: {message.result or message.subtype}")
                return message.structured_output, message.total_cost_usd or 0.0
    raise BenchError("The model call ended without a result")


def prepare_workspace(benchmark: Benchmark, candidate: Candidate, start: Path | None = None) -> Path:
    """A git repository outside this one, with only the files the agent may see. A follow-up starts from the result of an earlier run."""
    # A neutral path: it must not tell the agent, or a reviewer who finds it in a file, what is being tested.
    workspace = Path(tempfile.mkdtemp(prefix="project-")) / "app"
    if start:
        with tarfile.open(start / "workspace.tar.gz") as earlier:
            earlier.extractall(workspace.parent, filter="tar")  # keeps absolute symbolic links and modes, such as those of git hooks
    else:
        workspace.mkdir()
    for name in benchmark.manifest["workspace_files"]:
        target = workspace / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(benchmark.dir / name, target)
    if not start:
        (workspace / ".gitignore").write_text("bin/\nobj/\n.claude/\n", encoding="utf-8")
    # Copied, because the agent is not allowed to read anything inside this repository.
    if source := resolve_skill(candidate):
        shutil.rmtree(skill_location(candidate, workspace), ignore_errors=True)  # the copy of the earlier run
        shutil.copytree(source, skill_location(candidate, workspace), ignore=shutil.ignore_patterns(".git"))
    git = lambda *a: subprocess.run(["git", "-c", "user.name=Benchmark", "-c", "user.email=benchmark@example.test", "-c", "commit.gpgsign=false", *a],
                                    cwd=workspace, check=True, capture_output=True)
    if not start:
        git("init", "-b", "main")
        git("config", "user.name", "Benchmark")
        git("config", "user.email", "benchmark@example.test")
    else:
        git("worktree", "prune")  # worktrees outside the project did not come along
    git("add", "-A")
    git("commit", "--no-verify", "-m", "Follow-up task" if start else "Task description")
    return workspace


def _only_about_git(reply: Reply) -> bool:
    return all(q["decision_ids"] == ["git"] or q["outcome"] == "instruction" for q in reply.questions)


def resolve_skill(candidate: Candidate) -> Path | None:
    source = candidate.skill.get("source")
    if not source:
        return None
    if "path" in source:
        path = (ROOT / source["path"]).resolve()
    else:
        checkout = ROOT / ".cache" / "skills" / f"{candidate.skill['id']}-{source['ref'][:12]}"
        if not checkout.exists():
            # Only the one commit. Other branches could hold earlier results.
            subprocess.run(["git", "init", "--quiet", str(checkout)], check=True)
            subprocess.run(["git", "fetch", "--quiet", "--depth", "1", source["git"], source["ref"]], cwd=checkout, check=True)
            subprocess.run(["git", "checkout", "--quiet", "FETCH_HEAD"], cwd=checkout, check=True)
        path = checkout / source.get("subdir", "")
    if not path.is_dir():
        raise BenchError(f"Skill folder not found: {path}")
    return path


def skill_location(candidate: Candidate, workspace: Path) -> Path:
    source = candidate.skill["source"]
    if source["type"] == "plugin":
        return workspace.parent / "plugin" / candidate.skill["id"]
    return workspace / ".claude" / "skills" / source.get("install_as", candidate.skill["id"])


class Run:
    gateway: Gateway | None = None  # only for a model of another service

    def __init__(self, benchmark: Benchmark, candidate: Candidate, run_id: str, start: Path | None = None):
        self.benchmark, self.candidate, self.run_id = benchmark, candidate, run_id
        self.config = harness_config(benchmark)
        self.limits = benchmark.manifest["limits"]
        self.out = RESULTS / benchmark.id / run_id
        self.log = EventLog(self.out / "events.jsonl")
        self.transcript = (self.out / "transcript.jsonl").open("w", encoding="utf-8")
        self.harness_cost = 0.0
        self.interruptions = 0
        self.documents_read: set[str] = set()
        self.finished_at: float | None = None
        self.background: dict[str, str] = {}  # shell commands and subagents that still run in the background, with their type
        self.next_command: tuple[str, Reply] | None = None  # the open interruption between two steps
        self.reported: list[str] = []  # the reports of earlier steps
        self.report: list[str] = []  # the closing messages of this step
        self.snapshots: list[dict[str, Any]] = []
        self.owner = ProductOwner(benchmark, self._ask_matcher)
        # A model of another service that is known from the reviews. Every other name belongs to Claude Code.
        service = next((r for r in harness_config()["reviewers"] if r.get("service") and r["model"] == candidate.model), None)
        if service:
            self.gateway = Gateway(service, candidate.effort)
        self.start = start
        self.workspace = prepare_workspace(benchmark, candidate, start)
        self.first_commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=self.workspace, capture_output=True, text=True, check=True).stdout.strip()

    async def _ask_matcher(self, system: str, prompt: str, schema: dict[str, Any]) -> dict[str, Any]:
        m = self.config["matcher"]
        result, cost = await ask_structured(system, prompt, schema, m["model"], m["effort"])
        self.harness_cost += cost
        return result

    # --- the human ---------------------------------------------------------------------------

    def _open_interruption(self, channel: str, words: int, at: float | None = None) -> str:
        self.interruptions += 1
        ident = f"i{self.interruptions}"
        self.log.add("interruption", at=at, id=ident, channel=channel, words_read=words)
        return ident

    def _close_interruption(self, ident: str, reply: Reply) -> None:
        outcomes = {q["outcome"] for q in reply.questions}
        kind = outcomes.pop() if outcomes in ({"approval"}, {"pause"}, {"instruction"}) else "question"
        self.log.add("interruption_answered", id=ident, kind=kind, questions=reply.questions)

    def _documents(self, text: str) -> list[str]:
        """A human who is asked to approve a document reads it. Returns each version of a document once."""
        documents = []
        for name in set(MARKDOWN_PATH.findall(text)):
            path = Path(name) if name.startswith("/") else self.workspace / name
            if path.name == "TASK.md" or not path.is_file() or self.workspace not in path.resolve().parents:
                continue
            content = path.read_text(encoding="utf-8", errors="replace")
            if (key := f"{path}:{hash(content)}") not in self.documents_read:
                self.documents_read.add(key)
                documents.append(content)
        return documents

    async def _gate(self, tool: str, data: dict[str, Any], _context: Any) -> PermissionResultAllow | PermissionResultDeny:
        if tool == "AskUserQuestion":
            shown = "\n".join([q["question"] + " " + " ".join(f"{o.get('label', '')} {o.get('description', '')}" for o in q.get("options", [])) for q in data["questions"]])
            self.pauses = 0
            ident = self._open_interruption("form", count_words(shown))
            reply = await self.owner.answer_tool(data["questions"])
            self._close_interruption(ident, reply)
            return PermissionResultAllow(updated_input={**data, "answers": {q["question"]: text for q, text in zip(data["questions"], reply.fields)}})
        if tool == "ExitPlanMode":
            plan = str(data.get("plan", ""))
            ident = self._open_interruption("plan", count_words(plan))
            reply = await self.owner.correct(self.owner.approve_plan(), plan)
            self._close_interruption(ident, reply)
            if any(q["outcome"] == "contradiction" for q in reply.questions):
                return PermissionResultDeny(message=reply.text)
            if self.owner.planning:
                return PermissionResultDeny(message=f"{reply.text.split('.')[0]}. {STOP}")  # allowing it would start the work
            return PermissionResultAllow()
        self.log.add("permission_gate", tool=tool)
        return PermissionResultAllow()

    async def _guard(self, data: dict[str, Any], _tool_use_id: str | None, _context: Any) -> dict[str, Any]:
        """Records the effort in effect, and keeps the agent away from the answers and the review criteria."""
        level = (data.get("effort") or {}).get("level")
        if level:
            self.log.add("effort_seen", level=level, subagent="agent_id" in data)
        given = json.dumps(data.get("tool_input", {}))
        # The name of this folder, also as part of the name of a folder with session logs. And the service that the agent itself runs on, which would answer it here.
        if ROOT.name in given or (self.gateway and HOST in given):
            self.log.add("isolation_violation", tool=data.get("tool_name"))
            return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                           "permissionDecisionReason": "This path is outside the project."}}
        return {}

    # --- the loop ----------------------------------------------------------------------------

    def _options(self) -> ClaudeAgentOptions:
        plugins = []
        source = self.candidate.skill.get("source")
        if source and source["type"] == "plugin":
            plugins = [{"type": "local", "path": str(skill_location(self.candidate, self.workspace))}]
        return ClaudeAgentOptions(
            cwd=str(self.workspace), model=self.candidate.model, effort=self.candidate.effort,
            system_prompt={"type": "preset", "preset": "claude_code"},
            setting_sources=["project"],  # no personal skills, memory or settings of the operator
            plugins=plugins, permission_mode="default", can_use_tool=self._gate,
            hooks={"PreToolUse": [HookMatcher(hooks=[self._guard])]},
            strict_mcp_config=True, wait_for_background_agents=True, max_buffer_size=MAX_MESSAGE_BYTES,
            env={"GH_TOKEN": "", "GITHUB_TOKEN": "", **(self.gateway.environment() if self.gateway else {})},  # the agent must not act on the operator's account
            # Claude Code knows only its own prices, see _within_budget for the others.
            max_budget_usd=None if self.gateway else self.limits["budget_usd"] - (cost(self.log.events)["cost_usd"] or 0))

    def _within_budget(self) -> None:
        if self.gateway and self.gateway.used(everything=True)["cost_usd"] > self.limits["budget_usd"]:
            raise LimitReached(f"more than ${self.limits['budget_usd']}")

    async def execute(self) -> dict[str, Any]:
        self.started = datetime.now(timezone.utc).isoformat(timespec="seconds")
        status, error = "completed", None
        try:
            async with asyncio.timeout(self.limits["agent_minutes"] * 60):
                with aspire_cleanup(self.benchmark), self.gateway or nullcontext():
                    await self._converse()
        except (LimitReached, TimeoutError) as e:
            status, error = "limit_reached", str(e) or f"more than {self.limits['agent_minutes']} minutes"
        except Exception as e:  # noqa: BLE001 - the run is recorded as failed, with the reason
            status, error = "error", f"{type(e).__name__}: {e}"
        if self.gateway and status != "completed":  # a run that was cut off has a price too
            self.log.add("turn_end", **self.gateway.used(), num_turns=0, subtype="cut_off")
        self.log.add("run_end", at=self.finished_at, status=status, error=error)
        self.log.close()
        self.transcript.close()
        return self._record(self.out, self.candidate, self.log.events, status, error, self.workspace)

    def _record(self, out: Path, candidate: Candidate, events: list[dict[str, Any]], status: str, error: str | None, workspace: Path) -> dict[str, Any]:
        metrics = compute(events, self.config["developer_model"])
        source = resolve_skill(candidate)
        record = {
            "run_id": out.name,
            "started": self.started,
            "status": status,
            "error": error,
            "benchmark": {"id": self.benchmark.id, "version": self.benchmark.version, "fingerprint": self.benchmark.fingerprint()},
            "candidate": {
                "key": candidate.key,
                "skill": candidate.skill["id"],
                "skill_name": candidate.skill["name"],
                "skill_hash": tree_hash(source) if source else None,
                "steps": candidate.skill.get("steps"),
                "requested_model": candidate.model,
                "requested_effort": candidate.effort,
                "observed": metrics["observed"],
            },
            "harness": {"matcher": self.config["matcher"], "developer_model": self.config["developer_model"], "cost_usd": round(self.harness_cost, 4)},
            "workspace": str(workspace),
        }
        if self.start:
            record["started_from"] = self.start.name
        # The output of an npm build can be in any folder, and reviewers should not have to read it.
        record["as_committed"] = self.benchmark.manifest["analysis"]["profile"] == "web"
        archive(self.workspace, out, record["as_committed"])
        write_json(out / "run.json", record)
        write_json(out / "metrics.json", metrics)
        return record

    def _snapshot(self, skill_id: str, at: float, words: int) -> None:
        """Records the state between two steps as a finished run of its own. The run itself goes on."""
        candidate = Candidate.load(skill_id, self.candidate.model, self.candidate.effort)
        out = self.out.parent / new_run_id(candidate)
        log = EventLog(out / "events.jsonl")
        for event in [*self.log.events, {"t": at, "type": "final_message", "words_read": words}, {"t": at, "type": "run_end", "status": "completed", "error": None}]:
            log.add(**{("at" if k == "t" else k): v for k, v in event.items()})
        log.close()
        (out / "final-message.md").write_text("\n\n---\n\n".join(self.reported) + "\n", encoding="utf-8")
        # Its workspace goes on changing, so only the archived copy counts.
        self.snapshots.append({**self._record(out, candidate, log.events, "completed", None, out / "app"), "taken_from": self.run_id})
        write_json(out / "run.json", self.snapshots[-1])

    async def _converse(self) -> None:
        task = (self.benchmark.dir / "prompt.md").read_text(encoding="utf-8").strip()
        for session in self.candidate.sessions(task, follow_up=self.start is not None):
            again = True
            while again:
                self.background.clear()
                async with ClaudeSDKClient(self._options()) as client:
                    self.log.add("session_start")
                    if self.gateway:
                        self.gateway.start_session()
                    for step in session:
                        again = await self._take_step(client, step)

    async def _take_step(self, client: ClaudeSDKClient, step: Step) -> bool:
        """Returns whether the human has to take the same step again, in a fresh session."""
        if self.next_command:
            self._close_interruption(*self.next_command)
        self.report = []
        self.owner.step = step
        prompt, self.pauses, landing = step.prompt, 0, False
        said: list[str] = []
        commits = self._commits() if step.repeat else 0
        while True:
            await client.query(prompt)
            self.log.add("prompt_sent", words=count_words(prompt), command=step.command if prompt is step.prompt else None)
            turn = await self._receive(client)
            while turn:
                messages, result = turn
                if result.is_error:
                    raise (LimitReached if "max_budget" in result.subtype else RuntimeError)(result.subtype + ": " + str(result.result or result.errors or "")[:300])
                stopped = self.log.now()
                reply = await self.owner.answer_message(messages)
                turn = await self._until_background_task(client) if reply.state == "paused" and self.background else None
                if turn:
                    turn = (messages + turn[0], turn[1])
            final_text = "\n\n".join(messages)
            said += messages
            # The message that matters is the longest. The others say "still waiting" or "the subagent is back".
            main = max(range(len(messages)), key=lambda n: count_words(messages[n]))
            words, closing = count_words(messages[main]), "\n\n".join(messages[main:])
            # The human reads a document when asked about it, or when the step ends with one to approve.
            suggestion = reply.state == "finished" and not step.last and not step.report
            documents = self._documents(final_text) if reply.state == "question" or (suggestion and step.approval) else []
            words += sum(map(count_words, documents))
            # "Shall I commit this?" at the end is about finished work, and nobody comments on that.
            if suggestion or (reply.state != "finished" and not ((step.last or step.report) and _only_about_git(reply))):
                reply = await self.owner.correct(reply, "\n\n".join([*messages, *documents]), finished_step=suggestion)
            # Typing the command again is only useful as long as each round adds something.
            if reply.state == "finished" and step.repeat and not landing and self._commits() > commits and await self.owner.remains(said):
                if self.interruptions >= self.limits["interruptions"]:
                    raise LimitReached(f"{self.interruptions} interruptions")
                self.reported += [*self.report, closing]
                self.next_command = (self._open_interruption("command", words, at=stopped), self.owner.instruct(step.command))
                return True
            if reply.state == "finished" and (step.last or step.report) and not landing and self._unlanded():
                reply, landing = self.owner.land(), True
            if reply.state == "finished" and not step.last:
                if step.report:
                    self.reported += [*self.report, closing]
                if step.snapshot:
                    self._snapshot(step.snapshot, stopped, words)
                # The human reads the result and types the next command. Answered when that command is sent.
                self.next_command = (self._open_interruption("command", words, at=stopped), self.owner.instruct(step.next_command))
                return False
            if reply.state == "finished":
                self.finished_at = stopped
                self.log.add("final_message", at=stopped, words_read=words)
                (self.out / "final-message.md").write_text("\n\n---\n\n".join([*self.reported, *self.report, closing]) + "\n", encoding="utf-8")
                return False
            # A report that ends with "how shall I merge this?" belongs to the closing message.
            self.report = [*self.report, closing] if _only_about_git(reply) else []
            # The matcher ran while the agent was idle. It counts as waiting for the human, never as agent time.
            ident = self._open_interruption("message", words, at=stopped)
            self._close_interruption(ident, reply)
            self.pauses = self.pauses + 1 if reply.state == "paused" else 0
            if self.pauses > self.limits["consecutive_pauses"]:
                raise LimitReached(f"paused {self.pauses} times in a row without a question")
            if self.interruptions >= self.limits["interruptions"]:
                raise LimitReached(f"{self.interruptions} interruptions")
            prompt = f"{reply.text}\n\n{STOP}" if step.planning else reply.text

    def _commits(self) -> int:
        return int(subprocess.run(["git", "rev-list", "--all", "--count"], cwd=self.workspace, capture_output=True, text=True, check=True).stdout)

    def _changed_source(self) -> list[str]:
        git = lambda *a: subprocess.run(["git", *a], cwd=self.workspace, capture_output=True, text=True).stdout.splitlines()
        return [f for f in [*git("diff", "--name-only", self.first_commit), *git("ls-files", "--others", "--exclude-standard")] if f.endswith(SOURCE)]

    def _unlanded(self) -> bool:
        """Is there a branch with everything that is checked out, and more?"""
        git = lambda *a: subprocess.run(["git", *a], cwd=self.workspace, capture_output=True, text=True)
        return any(git("merge-base", "--is-ancestor", "HEAD", b).returncode == 0
                   for b in git("branch", "--format=%(refname:short)", "--no-merged", "HEAD").stdout.split())

    async def _until_background_task(self, client: ClaudeSDKClient) -> tuple[list[str], ResultMessage] | None:
        """The agent says it waits for a command or a subagent that runs in the background. The session resumes
        by itself when that ends, so a human would not have to do anything. The limit is for silence: it starts
        again whenever a subagent does something, and it ends when the agent itself goes on."""
        kinds = set(self.background.values())
        ident = f"background-{self.log.now()}"
        self.log.add("background_wait", kinds=sorted(kinds))
        if "local_agent" not in kinds:  # the work of a subagent is in the log already
            self.log.add("tool_start", id=ident, name="(background command)", parent=None, category="waiting_on_background", detail="")
        seconds, resumed = max(BACKGROUND_WAIT_SECONDS[k] for k in kinds), False
        try:
            async with asyncio.timeout(seconds) as limit:
                def at_work(subagent: bool) -> None:
                    nonlocal resumed
                    if subagent and not resumed:
                        limit.reschedule(asyncio.get_running_loop().time() + seconds)
                    elif not resumed:
                        resumed = True
                        limit.reschedule(None)
                        self.log.add("tool_end", id=ident, is_error=False)
                return await self._receive(client, at_work)
        except (TimeoutError, NoResult):
            return None
        finally:
            if not resumed:
                self.log.add("tool_end", id=ident, is_error=False)

    async def _receive(self, client: ClaudeSDKClient, at_work: Callable[[bool], None] = lambda subagent: None) -> tuple[list[str], ResultMessage]:
        """Reads until the session is idle. That can be several turns, because the agent takes a turn of its
        own when a background subagent reports back. Returns the closing message of each turn, because the
        questions can be in the first one and a remark about the subagent in the last. Calls at_work whenever
        the agent or a subagent does something."""
        text, messages, result = "", [], None
        async for message in client.receive_response():
            self.transcript.write(json.dumps({"t": self.log.now(), "type": type(message).__name__, "data": message}, default=_plain, ensure_ascii=False) + "\n")
            parent = getattr(message, "parent_tool_use_id", None)
            if isinstance(message, AssistantMessage):
                at_work(bool(parent))
                self._within_budget()
                self.log.add("model_seen", model=message.model, subagent=bool(parent))
                for block in message.content:
                    if isinstance(block, ToolUseBlock):
                        if not parent:
                            text = ""
                        if block.name not in HUMAN_TOOLS:
                            self.log.add("tool_start", id=block.id, name=block.name, parent=parent, category=categorise_tool(block.name, block.input),
                                         detail=str(block.input.get("command") or block.input.get("file_path") or block.input.get("skill") or block.input.get("description") or "")[:160])
                    elif isinstance(block, TextBlock) and not parent:
                        text += block.text + "\n"
            elif isinstance(message, UserMessage) and isinstance(message.content, list):
                for block in message.content:
                    if isinstance(block, ToolResultBlock):
                        self.log.add("tool_end", id=block.tool_use_id, is_error=bool(block.is_error))
                if self.owner.planning and len(files := self._changed_source()) >= MUCH_SOURCE:
                    raise RanAhead(f"during {self.owner.step.command.split()[0]}: {', '.join(files[:MUCH_SOURCE])}")
            elif isinstance(message, SystemMessage) and message.subtype == "init":
                self.log.add("session", tools=len(message.data.get("tools", [])), skills=message.data.get("skills"), plugins=message.data.get("plugins"),
                             cli_version=message.data.get("claude_code_version"))
            elif isinstance(message, TaskStartedMessage):
                if message.task_type in BACKGROUND_WAIT_SECONDS:
                    self.background[message.task_id] = message.task_type
            elif isinstance(message, TaskNotificationMessage) or (isinstance(message, TaskUpdatedMessage) and message.status in TERMINAL_TASK_STATUSES):
                self.background.pop(message.task_id, None)
            elif isinstance(message, SystemMessage) and message.subtype == "api_retry":
                self.log.add("api_retry", delay_ms=message.data.get("retry_delay_ms"))
            elif isinstance(message, ResultMessage):
                used = self.gateway.used() if self.gateway else {"cost_usd": message.total_cost_usd, "model_usage": message.model_usage}
                self.log.add("turn_end", **used, num_turns=message.num_turns, subtype=message.subtype)
                messages.append(text.strip() or str(message.result or ""))
                text, result = "", message
        if result is None:
            raise NoResult("the session ended without a result")
        return messages, result


def _plain(value: Any) -> Any:
    return getattr(value, "__dict__", None) or str(value)


def new_run_id(candidate: Candidate) -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    return f"{stamp}-{candidate.skill['id']}-{re.sub(r'[^a-z0-9]+', '-', candidate.model.lower())}-{candidate.effort or 'default'}"
