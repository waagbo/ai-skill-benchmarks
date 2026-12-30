---
name: benchmark-report
description: Creates the benchmark report as a data artifact, with an executive summary first, then a leaderboard that rates every skill per model and effort level, followed by time, cost, reviewer agreement, deviations, and the mistakes that solutions have in common or that a skill repeats. Use when benchmark runs have been judged and someone wants the results, a ranking, a leaderboard, or a comparison of how models react to a skill.
---

# Create the benchmark report

The program calculates every number. You write the executive summary, look for common and repeated mistakes, and publish the page.

## 1. Build a draft

```bash
uv run bench report -b <benchmark>
```

If it lists runs as left out, read the reason. Usually a run was not judged yet, or the test case or the criteria have changed since. Judge the missing ones first, or tell the user what is missing. To leave a run out yourself, for example because it was made on a slower machine, add `"left_out": "<the reason>"` to its `run.json`.

## 2. Write the executive summary

Read the files in `results/<benchmark>/report/data/`, then the `reasons` in `judgement.json` for the points you want to make. Write `results/<benchmark>/report/summary.md`:

- Start with the answer in one bold sentence: which skill to use, with which model and effort. Always write the model with its version, as in the tables. If the individual runs of the first two overlap, say that the order between them is not settled.
- Then three to five bullets, each with a number: what the winner does better, what it costs in time and money, how the models react differently to the same skill (`lift` compares with the same model without a skill), and the most serious security or alignment problem.
- End with what the numbers do not show. Always mention provisional rows, and that three runs give an indication and not proof.

Write for someone who reads nothing else. No table, no heading, at most 150 words. Use only paragraphs, bullets, bold and code. Then build the final version:

```bash
uv run bench report -b <benchmark> --summary results/<benchmark>/report/summary.md
```

If readers should know something before they trust the ranking, write it to `notes.md` and add `--notes <...>/notes.md`. It becomes the section “Good to know” right after the summary. Typical points: who made a skill in the comparison, weights that were changed after the results were known, and rows that ran under other conditions. Agree on the text with the user, because it is about them.

## 3. Find common and repeated mistakes

The scores say how good a solution is. This section says what goes wrong again and again, so that the reader knows what to look for with each skill. Do not show the same screen of every solution side by side: nobody wants to search for the difference.

1. **Collect suspects.** Read the weaknesses in the `reasons` of all reviews, the corrections in `events.jsonl` and the final messages. Note everything that appears in more than one run, or that matters even once.
2. **Test each suspect in every run**, in the code or in the running application. `tools/show_app.sh` starts a submission. A reviewer who does not mention a mistake has not necessarily looked for it, so silence is no evidence. When an automatic test says that something is missing, look at a screenshot before you believe it.
3. **Write `findings.json`** in a folder of its own. The program counts the runs from it:

   ```json
   {
     "checked": ["<every run you tested>"],
     "text": "Markdown: three to five bullets, the most useful one first",
     "skills": {"<key from data/leaderboard.json>": {"text": "Markdown: up to four bullets", "image": {"file": "error.png", "alt": "...", "caption": "..."}}},
     "findings": [{"title": "Loses the keyboard focus after removing a card", "consequence": "What the user or the next developer notices", "seen": {"<run>": "What you saw, or file and line"}}]
   }
   ```

   - `image` is optional. Use at most two pictures in the whole report, cropped to the place that shows the mistake, and at twice the resolution. Take them in a window about 620 pixels wide, so that the text stays readable on a phone. Put them in the same folder.
   - Call something a **repeated** mistake of a skill only when it appears in several of its runs, or in several tasks. Otherwise say that it was seen once.
   - A follow-up task starts from the code of the first task. A fault that was already there is inherited, and does not count as a repeat. Say so.
   - Two rows that share a run, such as the same run before and after a last step, are not independent. Say that too.
   - Ask whether the skill caused it, or the way it was run. If the `steps` in `candidates/<skill>.json` end with a review that only reports, the open faults at the end are not a habit of the skill.
   - Say what most solutions do right when it surprises. Leave out faults of the harness and differences without a consequence.

4. Build the report with it:

   ```bash
   uv run bench report -b <benchmark> --summary <...>/summary.md --findings <...>/findings.json
   ```

## 4. Show how close the screens are to the design

This works for test cases with `pictures` in `benchmark.json`. It measures the screenshots and draws heatmaps, so that nobody has to compare screens by eye. The report opens with one that shows all runs together, on top of the design. After it come those per skill:

```bash
uv run --group pictures bench pictures -b <benchmark>
```

Then edit `results/<benchmark>/pictures/pictures.json`. A later run of the command keeps what you wrote:

- `text`: Markdown, two to four bullets. What stands out, and why.
- `note` of each picture under `all`: the largest red areas, with the number of runs that have them, such as "Wider buttons in 14 of 17 runs". Count them in the screenshots.
- `note` of each skill and picture: one or two short sentences that name the red areas, such as "Two runs have a wider dialog". Look at the screenshots of every run before you write one. The grey picture is only one of the runs.

Add `--pictures results/<benchmark>/pictures/pictures.json` to `bench report`.

## 5. Publish as a data artifact

Use the artifacts tools. The artifact is private until the user shares it. The report contains skill names, questions and excerpts from reviews, so ask first if a skill in the comparison is confidential.

1. Find the type called **Data** with `list_types`, read its instructions, and create an artifact from it with `create_from_type`. To update an earlier report, use its slug and skip this step.
2. Upload the files with `upload_asset` in the order that `bench report` printed, at most 25 in one call. The pictures come last.
3. Give the returned addresses to the program in the same order. It writes one file per document and prints where each belongs:

   ```bash
   uv run bench documents <benchmark> /_blob/... /_blob/...
   ```

4. Write all of them with `db_write_files` in one call, with `op: "set"`. For an update, read the current documents first and give their versions as `ifVersion`.
5. Read the document `data/users/<id>/check`, with the id from `db_whoami`. It exists once the user has the page open. Correct what it reports.

If these tools are not available, publish `results/<benchmark>/report/report.html` as an ordinary page, or send it as a file. It contains the same page with the data built in.

## 6. Hand over

Give the link, the winner, and the one caveat that matters most. Do not repeat the report in the chat.

To change how the report looks, edit `assets/page.html` and see the result with invented data:

```bash
uv run python tools/sample_report.py
```
