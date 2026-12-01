# Our Project 3 system

You can start a new repository from this template with "Use this template" on GitHub, and this README covers that.
Or you can add p3 to the repository your team already has, and [ADD-P3.md](ADD-P3.md) covers that.

When you start from this template, replace this README with your own. Keep the setup steps, and write the one
command we should run to rerun your comparison.

## What p3 does for you

Without p3, you would write your own code to run your system on every case, score each answer, keep a log of every
run, and zip your repository for Gradescope. With p3, you write two functions, `predict` and `score`, and you use two
commands for everything else.

When you run `python -m p3 run`, you save yourself this work:

1. You don't write a loop to run and score your cases. p3 calls your `predict` and `score` on each case and prints
   the mean score and the cost. When one case raises an error, that case scores 0, and the other cases still run.
2. You can read every failure in one file. Each line of `runs/<run id>/predictions.jsonl` has the case's input, the
   correct answer, your output, the score and the cost, so you can group your failures for Milestone 2 without
   matching case ids across files.
3. You don't keep the experiment log by hand. p3 adds one line per run to `log.csv`, the experiment log that we ask
   for on the Project 3 page. p3 commits your code before each run, so each line has the commit of the code you ran.
4. You can see which cases changed between two runs. When you run the same cases twice, you get the ids of the cases
   that scored differently, which is the count we ask for in Milestone 2.
5. You hear about mistakes in your cases before you spend money on model calls. Before the first case runs, you get a
   warning for problems such as a case that is in both your dev and test sets, or a scorer example that scored
   differently from what you expected.
6. You can add your own metrics for the whole run, e.g. micro-F1. If you write `extra_metrics(results)` in `score.py`,
   p3 prints the metrics that `extra_metrics` returns under the mean score and saves them in
   `runs/<run id>/extra_metrics.json`.

When you run `python -m p3 pack`, you get `submission.zip` with your last commit and nothing else. Your `.env` with
your key and your `.venv/` folder stay out of the zip. If your upload would have 256 or more files, you get a
warning, because Gradescope refuses uploads of that size.

We grade with the same records. Every team's runs and log are in the same format, so we can rerun your code with our
own key and compare our scores with the scores in your log.

## Setup

1. Install [uv](https://docs.astral.sh/uv/) and git, and run `uv sync`.
2. Copy `.env.example` to `.env`, and put your Project 3 token from the course app in it. Keep the line
   `OPENAI_BASE_URL=...` from `.env.example`, so that your calls go through the course app.

## Files

| File | What goes in it |
|---|---|
| `system/predict.py` | Your system, a `predict(case)` function and an optional `setup()` |
| `score.py` | Your scorer, a `score(case, output)` function, and an optional `extra_metrics(results)` |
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
`correct`, `cost_usd` and `predict_seconds`. `predict_seconds` is how long your `predict` ran on that case, in seconds.
A line also has `source` if the case has one, `error` if the case raised one, and `score_cost_usd` if your `score`
returned a cost above 0. It also has any other keys that your `predict` or `score` returns. The run id is the time the run started, in UTC, e.g.
`2026-12-01T10-14-03`, and the `date` column of `log.csv` holds the same time, e.g. `2026-12-01T10:14:03Z`.

The first line of `log.csv` is exactly

```
date,commit,label,split,cases,partial,mean_score,correct,cost_usd,note
```

`label` is the version you ran, `split` is `dev`, `test` or `test2`, and `partial` is `yes` if only some cases ran.
You can add lines by hand with the same columns, and p3 keeps them.

When you run the same cases twice, p3 lists the ids of the cases that scored differently in the two runs.

## Metrics for the whole run

p3 computes the mean score, the number of correct cases and the cost for every run. If you want other metrics for
your project, e.g. micro-F1, write `extra_metrics(results)` in `score.py`, and p3 prints them and saves them in
`runs/<run id>/extra_metrics.json`.

The argument `results` is a list with one dictionary per case in the run. Each dictionary has the same fields as that
case's line in `predictions.jsonl`, including any other fields that your `score` function returned, e.g. `tp`, `fp` and
`fn`. With `--limit 20` the list has 20 dictionaries. Return a dictionary with one entry per metric. The key is the name
you choose for the metric, and the value is its number, e.g. `{"micro_f1": 0.68}`. p3 prints each entry under the mean
score and saves the dictionary in `runs/<run id>/extra_metrics.json`. p3 commits that file with the run. If
`extra_metrics` raises an error or returns something else, p3 prints a warning and saves the run without
`extra_metrics.json`.

`predict` can return more keys than `output` and `cost_usd`, e.g. the number of tokens, and `score` can return more
keys than `score` and `correct`, e.g. the counts you need for micro-F1. p3 saves them on the case's line of
`predictions.jsonl`. p3 leaves out a key that p3 already writes on that line (`id`, `input`, `expected`, `output`,
`score`, `correct`, `cost_usd`, `score_cost_usd`, `predict_seconds`, `error`, `no_cost` or `source`), and it warns you
the first time. If `predict` and `score` both return a key with the same name, p3 keeps the value from `score` and
warns you. p3 also leaves out a value that it can't save as JSON.

When your score can be any number from 0 to 1, e.g. an F1 score, you choose what `correct` means. In the example below,
an output is correct only when it has no wrong items and no missing items.

```python
def score(case, output):
    """Your metric for one case. p3 runs score on each case, and averages "score" over all the cases."""
    found, wanted = set(output), set(case["expected"])
    tp, fp, fn = len(found & wanted), len(found - wanted), len(wanted - found)
    f1 = 2 * tp / (2 * tp + fp + fn) if tp + fp + fn else 1.0
    return {"score": f1, "correct": fp == 0 and fn == 0, "tp": tp, "fp": fp, "fn": fn}


def extra_metrics(results):
    """Micro-F1 over all the cases, and the mean score of the cases your team wrote."""
    tp = sum(r.get("tp", 0) for r in results)
    fp = sum(r.get("fp", 0) for r in results)
    fn = sum(r.get("fn", len(set(r["expected"]))) for r in results)
    own = [r for r in results if r.get("source") == "own"]
    return {
        "micro_f1": 2 * tp / (2 * tp + fp + fn) if tp + fp + fn else 1.0,
        "mean_score_own_cases": sum(r["score"] for r in own) / len(own) if own else None,
    }
```

A case that raised an error in `predict` or `score` has no `tp`, `fp` or `fn`, so the example counts every expected
item of that case as missing. When you run `python -m p3 run` with these two functions, you see lines like these,
with made-up numbers:

```
  Mean score 0.62, 3 of 20 correct
  Extra metrics: micro_f1 0.68, mean_score_own_cases 0.55
  Cost $0.08
```

## Cost

`cost_usd` is the cost of the model calls for one case, in US dollars. To count it, write `import p3` at the top of
the file, start with `cost = 0.0`, and add this line after every model call in `predict` or `score`:

```python
cost += p3.cost_usd(response)
```

The line works for calls through the course app and for calls through OpenRouter. Return the total as `cost_usd`
from `predict`, and also from `score` if your `score` calls a model, e.g. a judge. p3 adds the cost from `score` to
the cost of the case and saves it on the case's line as `score_cost_usd`. The `cost_usd` column of `log.csv` is the
total for the run, including the calls that `score` made for your scorer examples.

If `predict` returns no cost, or 0, for every case in a run, p3 prints a warning after the run. If your team runs its
model on its own computer, the calls cost nothing, so you can return 0 and ignore the warning.

LangChain removes the cost field from the response, and DSPy keeps it in a different place. If you use either one,
see the Project 3 page of the course app for how to read the cost.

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
