# Our Project 3 system

You can start a new repository from this template with "Use this template" on GitHub, and this README covers that.
Or you can add p3 to the repository your team already has, and [ADD-P3.md](ADD-P3.md) covers that.

When you start from this template, replace this README with your own. Keep the setup steps, and write the one
command we should run to rerun your comparison.

## Setup

1. Install [uv](https://docs.astral.sh/uv/) and git, and run `uv sync`.
2. Copy `.env.example` to `.env`, and put your Project 3 token from the course app in it. Keep the line
   `OPENAI_BASE_URL=...` from `.env.example`, so that your calls go through the course app.

## Files

| File | What goes in it |
|---|---|
| `system/predict.py` | Your system, a `predict(case)` function and an optional `setup()` |
| `score.py` | Your scorer, a `score(case, output)` function |
| `data/dev.jsonl`, `data/test.jsonl` | Your cases, one JSON object per line, with `id`, `input`, `expected`, and `source` (`public`, `own` or `generated`). After you read a test answer by hand, add `"label_checked": "ok"` or `"fixed"`. An optional second test set goes in `data/test2.jsonl`. |
| `scorer_examples.jsonl` | A right output and an almost right output for one dev case, e.g. `{"id": "dev-001", "output": ..., "expected_score": 0}` |
| `data/inputs/`, `data/manifest.jsonl` | Your saved inputs. If you keep a large file out of git, list it in `data/manifest.jsonl` with a URL where we can download it. |
| `runs/`, `log.csv` | Written by `p3 run`. |
| `failures.md` | Your groups of failures, for Milestone 2 |

## Commands

Run these from the top folder of the repository. They need Python 3.10 or newer. If you use uv, start each command
with `uv run`, e.g. `uv run python -m p3 run --split dev`.

| Command | What it does |
|---|---|
| `python -m p3 run --split dev` | Reads your cases and warns you about problems, scores your scorer examples, commits your code, runs `predict` and `score` on each case, saves the run in `runs/<run id>/predictions.jsonl`, adds a line to `log.csv`, and commits both. Add `--limit 20` or `--ids dev-001 dev-002` for a partial run, `--label "<the version you run>"` for the label column, `--note "..."` for the note column, and `--workers 4` to run 4 cases at the same time. Use `--split test` or `--split test2` for your test sets. |
| `python -m p3 pack` | Zips your last commit into `submission.zip` for Gradescope, and warns you about changes you haven't committed. Gradescope refuses uploads of 256 or more files or over 100 MB, so p3 warns you then too. |

A case whose `predict` or `score` raises an error, or returns something in the wrong form, scores 0, and the run
goes on. We end a run before any case runs for these mistakes in your cases:

1. a case with no `id`, `input` or `expected`;
2. an id that two cases in the same file use;
3. a line that isn't valid JSON.

We also end it before any case runs when a commit would be unsafe or `log.csv` doesn't fit:

1. a key from your `.env` inside a file that p3 would commit, or in `--label` or `--note`;
2. a `.env` file or a Python environment folder (e.g. `.venv/`) that git already has or that p3 would commit;
3. a `log.csv` whose first line isn't exactly the header below, or a `.gitignore` that lists `runs/` or `log.csv`.

Each message starts with "Problem" and says how to fix it. Everything else is a warning, and the run goes on.

Each line of `runs/<run id>/predictions.jsonl` holds one case, with its `id`, `input`, `expected`, `output`, `score`,
`correct` and `cost_usd`, and `error` if the case raised one. The run id is the time the run started, in UTC, e.g.
`2026-12-01T10-14-03`, and the `date` column of `log.csv` holds the same time, e.g. `2026-12-01T10:14:03Z`.

The first line of `log.csv` is exactly

```
date,commit,label,split,cases,partial,mean_score,correct,cost_usd,note
```

`label` is the version you ran, `split` is `dev`, `test` or `test2`, and `partial` is `yes` if only some cases ran.
You can add lines by hand with the same columns, and p3 keeps them.

When you run the same cases twice, p3 lists the ids of the cases that scored differently in the two runs.

## Models outside OpenAI

You call OpenAI models through the course app, with your Project 3 token in `OPENAI_API_KEY`, and we pay for those
calls from your team budget. For a model outside OpenAI, your team uses its own OpenRouter key, and your team pays
OpenRouter.

1. Make one OpenRouter key just for this project, and set a credit limit on it in your OpenRouter account.
2. Put the key in `.env` as `OPENROUTER_API_KEY=...`. Keep keys only in `.env`, and never put them in Slack, the
   repository or Gradescope.
3. On every OpenRouter request in `system/predict.py`, name one provider and turn fallbacks off, as in the comment at
   the top of that file. Then our rerun of your code goes to the same provider as your runs.

If a key may have leaked, delete it in your OpenRouter account and make a new one.
