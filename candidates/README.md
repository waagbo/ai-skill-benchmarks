# Skills to benchmark

One JSON file per skill. The file name is the id.

```json
{
  "id": "my-skill",
  "name": "My skill",
  "source": { "type": "skill", "path": "../my-skills/my-skill" },
  "prompt_prefix": "/my-skill ",
  "aliases": ["other names that would reveal the skill to a reviewer"]
}
```

| Field | Meaning |
| --- | --- |
| `source` | `null` for the baseline. Otherwise `type` is `skill` (a folder with `SKILL.md`) or `plugin` (a Claude Code plugin). Give a local `path`, or `git`, a fixed `ref` and optionally a `subdir` |
| `prompt_prefix` | Text in front of the prompt, for example the slash command. Leave it empty to test whether the skill is picked up by itself. For a plugin, the command is `/<plugin>:<skill>` |
| `steps` | For a workflow with several commands, instead of `prompt_prefix`. See below |
| `experiment` | `true` for a skill that is run and rated, but not compared with the others yet. The report leaves its runs out |
| `aliases` | Words that are removed from everything a reviewer sees. The id and the name are always removed, so choose an id that is not a common word in code |

### Workflows with several commands

Some skills are a chain of commands that only a human can start. List them as `steps`:

```json
"steps": [
  { "prompt": "/my-plugin:setup", "done": "the configuration files are written" },
  { "prompt": "/my-plugin:plan {task}", "done": "the plan is saved" },
  { "prompt": "/my-plugin:build The plan that you find in the repository.", "fresh_session": true }
]
```

- `{task}` stands for the prompt of the test case. Exactly one step contains it.
- In the steps before that one, the human leaves it to the agent how it works and where it keeps its issues and documents. Questions about the application and its technology get the same answers as in any other step.
- In every step before the work itself, the human adds that nothing should be built yet, and that it starts the next step. Otherwise the agent takes "looks good to me" as the order to build everything.
- `done` tells the matcher when a step is over, so the human can type the next command. The last step ends like any other run.
- `fresh_session` starts the step without the conversation so far.
- `approval` is for a step that ends with a document the human has to approve. Reading it then counts as developer time, and the next command is the approval.
- `report` is for a step that finishes the work before the last step, such as a build with a review after it. Its closing message is kept for the reviewers.
- `snapshot` names another candidate that ends with this step. One build then gives two runs: the state after this step for that candidate, and the state at the end for this one. Use it to see what the remaining steps add. Without it, the differences between two builds would hide a small effect. Do not run the other candidate separately in the same round.
- `repeat` is for a command that builds one part of the work at a time. It says what is true as long as work remains, for example "a slice of the outline is not built yet". The human types the same command again, in a fresh session, until that is no longer true or a round adds no commit.
- `once` is for a step that only makes sense in a new project, such as the setup. A follow-up task leaves it out, because it goes on from the result of the first task.
- Each command after the first counts as an interruption, because the human has to come back and type it.

Take the commands from the documentation of the skill. If it does not say how to get from a task to a finished application, leave the skill out. An invented workflow would test the invention.

The model and the effort level are not part of this file. They are given for each run, so the same skill can be compared across models:

```bash
bench run -b csharp-task-board -s baseline my-skill -m opus sonnet -e medium high
```

Every run stores a hash of the skill, so a later version of the same skill can be told apart.
