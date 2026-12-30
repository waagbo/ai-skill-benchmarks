---
name: benchmark-orchestrator
description: Runs AI coding skills against a benchmark in this repository, with a standardised human who answers every question the same way, and logs time, interruptions, question accuracy and cost. Also improves the test case from what the runs showed. Use when someone wants to benchmark, compare or test a skill, model or effort level, or asks for feedback on a test case. For scores use benchmark-judge, for the leaderboard use benchmark-report.
---

# Run a skill benchmark

You start the runs and watch over them. You do not play the human yourself. The program `bench` does that, because a program gives the same answer every time and measures with its own clock.

What the standardised human does:

- It picks the matching decision in `benchmarks/<id>/answers.json` for each question, and sends that text word for word. A small model only recognises which decision a question is about. It never writes an answer.
- When no decision matches, it says that it has no preference. That question becomes feedback for the test case.
- It approves designs and plans, and asks the agent to go on when it stops without a question.
- When the agent suggests something that clearly contradicts `TASK.md` or a fixed position, it quotes the suggestion and the statement, and asks for a change. This happens before the work is finished, and never for the finished result.

## 1. Agree on the comparison

Clarify these points if the user has not given them:

| Point | Default |
| --- | --- |
| Test case | `csharp-task-board` |
| Follow-up | Not included. `csharp-task-board-follow-up` shows how well a skill prepares its project for the next change. It goes on from finished runs of the first test case |
| Skills | The skills the user names, plus `baseline`, which shows what a skill adds |
| Models and effort levels | One combination. When you talk about a model, include its version. Before the first run that is the version you expect, afterwards the one that `run.json` shows. More combinations show how models react to a skill, and multiply time and cost |
| Runs | 3 for each combination of skill, model and effort. Repeatability needs them |

If a skill has no file in `candidates/`, create one as described in `candidates/README.md`. Fix it to a commit.

## 2. Check, then show the size

```bash
uv run bench doctor
uv run bench check
uv run bench run -b <benchmark> -s baseline <skill> -m <model> -e <effort> --dry-run
```

The dry run prints the highest possible time and cost. Show both to the user and wait for a go-ahead, unless they already agreed to that size.

## 3. Run

Start the same command without `--dry-run` in the background. Runs happen one after the other, in rounds, so a disturbance does not hit one skill only.

While runs are in progress:

- Do nothing else that is heavy on the machine. It would show up as agent time.
- Do not help the agent, and do not edit anything in `benchmarks/<id>/`. Either makes the runs incomparable.

A run ends as `error` with `RanAhead` when the agent starts the work during a planning step of a workflow. Read what the human said just before. It may have sounded like the order to build everything, which is a mistake in the harness and not in the skill.

Each run ends as `completed`, `limit_reached` or `error`. The first two count. Repeat a run that ended with `error`, because that is a technical failure and not a result.

Then build, analyse and test what was made:

```bash
uv run bench evaluate -b <benchmark>
```

Tell the user briefly how the runs went: status, agent time, developer time, interruptions, cost, and the acceptance checks that failed. If a run was served by another model or effort level than requested, say so. Do not draw conclusions about quality yet. Continue with benchmark-judge.

### On several machines

Two runs never share a machine. They use the same port, and each would slow the other down. To save time, give each machine its own skills:

1. On each new machine, run `python3 tools/prepare_machine.py`. It fills the package caches and prints how fast the machine is. Leave out a machine that is more than a quarter slower than the others.
2. Run, evaluate and judge there.
3. Move the results with `uv run bench pack -b <benchmark> --folder transfer --names <file>` and, on the machine that makes the report, `uv run bench unpack` with the same options. Packed results name no model, so they can go through the repository. The file with the names cannot. The transcripts stay behind, because they are large. To move them too, run `bench pack` again with `--transcripts --private <words such as the name of the user>` and another folder.

A follow-up needs the finished application, so it runs on the machine that built it.

## 4. Give feedback on the test case

```bash
uv run bench feedback -b <benchmark>
```

It lists facts. Judge what they mean:

| Fact | Likely meaning | Improvement |
| --- | --- | --- |
| `answer_bank_gaps` | The human had no position | Add a decision if the answer affects the result. Leave it out if it is a technical detail |
| `contradictions` | The agent misread the task, or the statement is unclear | Check that each one is a real contradiction. If several skills make the same one, make `TASK.md` clearer |
| `asked_in_most_runs` | Everyone needs to know this | State it in `TASK.md`, unless it is a deliberate gap |
| `deliberate_gaps_never_asked` | No skill noticed the gap | Keep it, if it separates good skills from others. Drop it, if it is far-fetched |
| `checks_that_always_fail` | The check is wrong, or `TASK.md` is unclear | Read the reason in `acceptance.json` before you blame the submissions |
| `checks_that_always_pass` | Does not separate the skills | Keep it when it protects something important |
| `requirements_never_met` | Too hard, or unclear | Make the text more precise |
| `reviewers_disagree` | The anchors of the criterion are vague | Suggest better anchors in the benchmark-review skill |
| `isolation_violations` | The agent looked outside its project | Read `events.jsonl`. A search in passing is harmless. Looking for the answers is not |

Also read some matches in `question-cache.json`. A question that was matched to the wrong decision gets a wrong answer in every run. Correct the entry, and make the `about` text of the decision clearer.

Write your judgement and proposals to `benchmarks/<id>/feedback/<version>.md`. Change the test case only after the user agrees, and only between comparisons. Raise `version` in `benchmark.json` when you do. Results from before the change are then left out of the report.

## Where the numbers are

| File in `results/<benchmark>/<run>/` | Content |
| --- | --- |
| `run.json` | Skill, requested and observed model and effort, status, version of the test case |
| `metrics.json` | Agent time by activity, developer time, interruptions, question accuracy, cost |
| `events.jsonl` | Every event with its time, including each question and the answer it got |
| `submission.tar.gz` | The source code that the agent left |

Definitions are in `docs/metrics.md`.
