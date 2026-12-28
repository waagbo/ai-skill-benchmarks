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
| `aliases` | Words that are removed from everything a reviewer sees. The id and the name are always removed, so choose an id that is not a common word in code |

The model and the effort level are not part of this file. They are given for each run, so the same skill can be compared across models:

```bash
bench run -b csharp-task-board -s baseline my-skill -m opus sonnet -e medium high
```

Every run stores a hash of the skill, so a later version of the same skill can be told apart.
