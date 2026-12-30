# AI skill benchmarks

Measures how much a skill really helps an AI coding agent. Every skill gets the same task, the same answers to its questions and the same blind review. The result is a leaderboard for each combination of **skill, model and effort level**.

```mermaid
flowchart LR
  R[Run<br>3 times per combination] --> E[Evaluate<br>build, analyse, test]
  E --> J[Judge<br>5 blind reviews]
  J --> P[Report<br>summary and leaderboard]
  E --> F[Feedback<br>improves the test case]
```

## Skills

Ask Claude Code in this repository, for example: *"Benchmark my-skill against no skill on the task board, with opus and sonnet at high effort."*

| Skill | Does |
| --- | --- |
| `benchmark-orchestrator` | Runs the skills with a standardised human who always gives the same answers. Logs time, interruptions, questions and cost. Gives feedback on the test case |
| `benchmark-review` | Sets the criteria and how to review |
| `benchmark-judge` | Gets blind reviews from two models and drops the highest and the lowest score |
| `benchmark-report` | Creates a data artifact with an executive summary and a leaderboard |

## Run it yourself

```bash
uv sync
```

```bash
uv run bench doctor
```

```bash
uv run bench run -b csharp-task-board -s baseline my-skill -m opus sonnet -e high --dry-run
```

Without `--dry-run`, the last command starts the runs. After that come `evaluate`, `judge`, `repeatability` and `report`, each with `-b csharp-task-board`. `uv run bench --help` lists everything.

To check the harness itself for a few cents, use the small test case `smoke` with `-m haiku -e low -n 2`.

> **Use a container or a virtual machine that you can throw away.** The agent under test may run any command without asking. A full run of `csharp-task-board` may take up to 300 minutes and cost up to 60 US dollars. The dry run shows the limit for your selection.

### Requirements

Tested on Ubuntu 24.04 with these versions:

| Program | Version | Used for |
| --- | --- | --- |
| [uv](https://docs.astral.sh/uv/) | | Python environment of the harness |
| Claude Code, signed in | 2.1.358 | The agent, the reviewers and the standardised human |
| .NET SDK | 10.0.116 | Building and analysing |
| Docker | 29.10.2 | PostgreSQL, started by Aspire |
| Node.js with Playwright | 22.24, 1.63 | Acceptance suite, and building and analysing web projects. `require('playwright')` must work, so set `NODE_PATH` for a global installation |
| Semgrep | 1.190.0 | `uv tool install semgrep==1.190.0` |
| Lizard | 1.26.2 | `uv tool install lizard==1.26.2` |

`tools/setup_vm.sh` installs all of this on an empty Ubuntu virtual machine. The top of the file says how to create one with Colima on a Mac, sealed off from your files and your network. Sign in to Claude Code inside it afterwards. Then run `python3 tools/prepare_machine.py`, which fills the package caches and measures the speed. Compare agent time only between runs on machines with the same speed.

`tools/show_app.sh <folder>` starts a finished submission and opens it in the browser. The code of a run is in `submission.tar.gz` in its folder in `results/`.

### Look at finished runs

[ai-skill-benchmarks-results](https://github.com/waagbo/ai-skill-benchmarks-results) has a branch for every run, with the code, screenshots, questions and answers, reviews, scores and logs. This command adds new runs to a clone of it:

```bash
uv run bench publish --repository ../ai-skill-benchmarks-results --names .work/names.json --private "my name"
```

It takes the names of models, personal details and the messages about your account out of the logs, and stops when it finds a key. Still read the logs of a new kind of run yourself before you push them. A public repository also has a price: an agent with internet access could find earlier solutions there.

## Structure

```
.claude/skills/          the four skills
benchkit/                the harness (command: bench)
benchmarks/<id>/         one folder per test case
candidates/              one file per skill to test
config/                  weights, reviewers, model of the human
docs/                    metrics.md, static-analysis.md
results/<id>/            runs, scores and reports
tools/static-analysis/   analyzers, rules and calibration
```

- [What the metrics mean](docs/metrics.md)
- [Can static analysis back the reviews?](docs/static-analysis.md)
- [Adding a skill](candidates/README.md)

## The first test case: C# task board

A task board in the style of Trello, with Blazor WebAssembly, Fluent UI Blazor, PostgreSQL with migrations, and .NET Aspire.

![Reference design with the most important features numbered](benchmarks/csharp-task-board/reference/board-annotated.png)

`TASK.md` leaves six points open on purpose, such as what happens when a card is removed. The product owner has a clear wish for each, but tells it only when asked. This separates skills that ask good questions from skills that guess.

## The follow-up: does a skill prepare its project for the next change?

`csharp-task-board-follow-up` adds comments, viewers and live updates. Each skill goes on from the application that it built itself in the first test case, with everything it left there: documentation, tests, coding standards and git hooks. The existing database has to survive.

```bash
uv run bench run -b csharp-task-board-follow-up -s baseline my-skill -m sonnet -e high --dry-run
```

It needs a finished run of the first test case for each combination. With several, the follow-up runs take turns. A difference in the follow-up therefore comes from the skill **and** from the application it had to work with. That is intended, because a team lives with both.

## The second test case: a table as a web component

`web-component-table` asks for a table without any dependencies, as one web component that is ready to use in plain HTML, React and Blazor. It has search, sorting, filters, paging in the browser and on a server, nested tables in two levels, and a documentation page. It has to stay fast with 10,000 rows.

![Reference design with the most important features numbered](benchmarks/web-component-table/reference/table-annotated.png)

Here too, `TASK.md` leaves six points open on purpose, such as where rows without a value go when the table is sorted. The acceptance suite tests all three demos, measures the speed in the browser, and uses the component on a page of its own with other data.

## Adding a test case

Copy the folder of an existing one. Each file has one purpose:

| File | Purpose | Seen by the agent |
| --- | --- | --- |
| `TASK.md`, `reference/` | The task and the reference design | Yes |
| `prompt.md` | The first message | Yes |
| `answers.json` | The fixed positions of the product owner. Mark points that `TASK.md` leaves open on purpose with `deliberate_gap` | Only as answers to questions |
| `requirements.json` | What the reviewers check | No |
| `instructions.json` | The explicit instructions, for alignment, with automatic checks | No |
| `acceptance/` | A black-box test of the running application | No |
| `benchmark.json` | Version, limits, curves for the scores, how to start the application | No |
| `question-cache.json` | Written by the harness: which question means which decision. Commit it, so everyone gets the same matches | No |
| `feedback/` | What the runs showed about the test case | No |

For a follow-up, set `continues` in `benchmark.json` to the id of the first test case. It inherits the answers and the instructions, so list only what is new or different. `acceptance.upgrade` is a script that creates data with the old version and looks for it in the new one.

In `benchmark.json`, `analysis.profile` is `dotnet`, or `web` to add TypeScript, React and npm. With `web`, reviewers do not get to see files that the project leaves out in its `.gitignore`. `acceptance.requires` lists `docker` if the application needs it.

Then run `uv run bench check`. If an acceptance suite can be wrong, test it too. `node benchmarks/<id>/acceptance/selftest.js` runs the suite against a correct application and against several broken ones.

Raise `version` with every change. Older results are then left out of the report, because they are no longer comparable.

## Tests

```bash
uv run pytest
```
