---
name: benchmark-judge
description: Gets independent blind reviews of every benchmark run and combines them with Olympic scoring, where the best and the worst score do not count. Also rates how similar repeated runs are. Use when benchmark runs are finished and need scores, when someone asks to judge or rate submissions, or asks why a submission got its score. The criteria themselves are in benchmark-review.
---

# Judge benchmark submissions

You organise the reviews. You never score anything yourself, and you do not adjust a score afterwards. You may know which skill made a submission, and the reviewers must not.

## Judge

The runs must have been evaluated first (`uv run bench evaluate -b <benchmark>`). Then:

```bash
uv run bench judge -b <benchmark>
uv run bench repeatability -b <benchmark>
```

Both skip what is already done, so they can be repeated safely. If the panel has grown, only the missing reviews are made. The panel is `reviewers` in `config/harness.json`: five of one model and two of another. It also limits what one review may cost. Tell the user the upper limit before you start, unless they already agreed.

What happens for each submission:

1. **Blinding.** The submission gets a random name. Planning documents and traces of tools are removed, and names of skills and models are blanked out. Reviewers do not learn about time, cost or questions either.
2. **Seven reviews.** Separate sessions with the same criteria work at the same time. None sees another review.
3. **Olympic scoring.** For each criterion the highest and the lowest score are dropped, and the other five are averaged.
4. **Caps.** If the build failed or the application did not start, some criteria have a highest possible score. The caps are in `criteria.json` of the benchmark-review skill.

Repeatability is rated in the same way, but once for all runs of the same skill, model and effort. 10 means almost no differences between the solutions, 1 means completely different ones.

## Check the reviews

Look at `results/<benchmark>/<run>/judgement.json`:

- **Spread.** If `counted_spread` is 2 or more, the reviewers saw different things. Read the `reasons`. Mention it to the user together with the score.
- **Guesses.** `origin_guesses` shows whether the blinding worked. If a reviewer named the right skill or model, find out what gave it away. Add the word to `aliases` in `candidates/<skill>.json`, then judge again with `--force`.
- **Dropped scores.** A dropped score can still be right. If one reviewer found a serious security hole that nobody else mentions, check the code and tell the user. Do not change the score.

If a review is broken or a setting was wrong, repeat it for all submissions in the comparison, not only for the one that looks odd. Repeating a single one until it fits is how bias gets in.

When all submissions have scores, continue with benchmark-report.
