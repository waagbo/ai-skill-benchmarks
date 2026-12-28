---
name: benchmark-report
description: Creates the benchmark report as a data artifact, with an executive summary first, then a leaderboard that rates every skill per model and effort level, followed by time, cost, reviewer agreement and deviations. Use when benchmark runs have been judged and someone wants the results, a ranking, a leaderboard, or a comparison of how models react to a skill.
---

# Create the benchmark report

The program calculates every number. You write the executive summary and publish the page.

## 1. Build a draft

```bash
uv run bench report -b <benchmark>
```

If it lists runs as left out, read the reason. Usually a run was not judged yet, or the test case or the criteria have changed since. Judge the missing ones first, or tell the user what is missing.

## 2. Write the executive summary

Read the files in `results/<benchmark>/report/data/`, then the `reasons` in `judgement.json` for the points you want to make. Write `results/<benchmark>/report/summary.md`:

- Start with the answer in one bold sentence: which skill to use, with which model and effort. Always write the model with its version, as in the tables. If the individual runs of the first two overlap, say that the order between them is not settled.
- Then three to five bullets, each with a number: what the winner does better, what it costs in time and money, how the models react differently to the same skill (`lift` compares with the same model without a skill), and the most serious security or alignment problem.
- End with what the numbers do not show. Always mention provisional rows, and that three runs give an indication and not proof.

Write for someone who reads nothing else. No table, no heading, at most 150 words. Use only paragraphs, bullets, bold and code. Then build the final version:

```bash
uv run bench report -b <benchmark> --summary results/<benchmark>/report/summary.md
```

## 3. Publish as a data artifact

Use the artifacts tools. The artifact is private until the user shares it. The report contains skill names, questions and excerpts from reviews, so ask first if a skill in the comparison is confidential.

1. Find the type called **Data** with `list_types`, read its instructions, and create an artifact from it with `create_from_type`. To update an earlier report, use its slug and skip this step.
2. Upload the data files with `upload_asset`, all in one call and in the order that `bench report` printed.
3. Give the returned addresses to the program in the same order. It writes one file per document and prints where each belongs:

   ```bash
   uv run bench documents <benchmark> /_blob/... /_blob/...
   ```

4. Write all of them with `db_write_files` in one call, with `op: "set"`. For an update, read the current documents first and give their versions as `ifVersion`.
5. Read the document `data/users/<id>/check`, with the id from `db_whoami`. It exists once the user has the page open. Correct what it reports.

If these tools are not available, publish `results/<benchmark>/report/report.html` as an ordinary page, or send it as a file. It contains the same page with the data built in.

## 4. Hand over

Give the link, the winner, and the one caveat that matters most. Do not repeat the report in the chat.

To change how the report looks, edit `assets/page.html` and see the result with invented data:

```bash
uv run python tools/sample_report.py
```
