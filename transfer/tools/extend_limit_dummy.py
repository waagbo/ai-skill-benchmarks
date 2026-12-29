"""A stand-in for a run, to test extend_limit.py:  .venv/bin/python transfer/tools/extend_limit_dummy.py <name> <folder>

Uses the real Run.execute with its real limit of 1 minute. Only the conversation is replaced: it reads lines from a
subprocess, inside a nested timeout of an hour like the one in _until_background_task."""
import asyncio, json, sys, time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from benchkit.driver import EventLog, Run

name, folder = sys.argv[1], Path(sys.argv[2]) / sys.argv[1]
CHILD = "import time\nfor n in range(100000):\n    print(n, flush=True); time.sleep(1)"


class Dummy(Run):
    pass


Dummy.__name__ = "Run"
Dummy.__module__ = "benchkit.driver"


async def converse(self):
    child = await asyncio.create_subprocess_exec(sys.executable, "-c", CHILD, stdout=asyncio.subprocess.PIPE)
    self.child, self.ticks = child, []
    try:
        async with asyncio.timeout(3600):
            while line := await child.stdout.readline():
                self.ticks.append((time.monotonic(), int(line)))
        self.child_ended_early = True
    finally:
        self.child_alive_at_end = child.returncode is None
        if child.returncode is None:
            child.kill()
        await child.wait()


run = object.__new__(Dummy)
run.limits, run.run_id, run.finished_at, run.out, run.candidate, run.workspace = {"agent_minutes": 1}, name, None, folder, None, None
run.log = EventLog(folder / "events.jsonl")
run.transcript = (folder / "transcript.jsonl").open("w")
run._converse = converse.__get__(run)
run._record = lambda out, candidate, events, status, error, workspace: {"status": status, "error": error}
run.ballast = [{"n": n, "text": [str(n)]} for n in range(300_000)]  # the memory of a long run, which the search has to go through
record = asyncio.run(run.execute())
times, numbers = [t for t, _ in run.ticks], [n for _, n in run.ticks]
print(json.dumps({"name": name, **record, "seconds": round(time.monotonic() - run.log.start, 1), "ticks": len(numbers),
                  "none_lost": numbers == list(range(len(numbers))), "longest_gap": round(max(b - a for a, b in zip(times, times[1:])), 2),
                  "child_alive_at_end": run.child_alive_at_end}))
