# Add p3 to your repository

If your team already has a repository with your data and your evaluation code, you can keep it and add p3 to it.
You don't need to make a new repository from our template. Follow the steps below in the top folder of your
project, which is the folder where you will run p3.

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

## 1. Add p3

You can add p3 in one of two ways.

- If you use uv and your project has a `pyproject.toml`, run

  ```
  uv add git+https://github.com/heathermiller/eais-p3-template#subdirectory=p3
  ```

  and commit `pyproject.toml` and `uv.lock`. Then start each p3 command with `uv run`. With pip, run
  `pip install "git+https://github.com/heathermiller/eais-p3-template#subdirectory=p3"` instead.
- Or copy the `p3/` folder from [our template](https://github.com/heathermiller/eais-p3-template) into the top
  folder of your project, and commit it.

p3 needs Python 3.10 or newer and git, and nothing else. Make sure that your `.gitignore` has these lines, so that
p3 never commits your key or your Python environment, and that it doesn't list `runs/` or `log.csv`:

```
.env
.env.*
!.env.example
.venv/
__pycache__/
submission.zip
```

Put your Project 3 token in a file named `.env` in the same folder, with the course app's address, so that your
calls go through the course app:

```
OPENAI_API_KEY=<your Project 3 token>
OPENAI_BASE_URL=https://eais-discussion-production.up.railway.app/api/p3
```

If you call models through OpenRouter, add `OPENROUTER_API_KEY=...` too. Your code must read `OPENAI_API_KEY` and
`OPENAI_BASE_URL` from the environment, as the OpenAI library does by default, so that we can rerun it with our own
values.

## 2. Put your cases in our format

p3 reads your cases from `data/dev.jsonl` and `data/test.jsonl`. Each line holds one case as a JSON object with
these fields:

- `id`, a name for the case that no other case in the file uses, e.g. `"dev-001"`;
- `input`, what your system gets;
- `expected`, the correct answer that your scorer compares with;
- `source`, which is `"public"`, `"own"` (written by your team) or `"generated"`;
- `label_checked`, which you add to a test case after you read its answer by hand, `"ok"` or `"fixed"`.

The input and the expected answer can be any JSON value, e.g. text or an object. If an input is a long file, save
the file in `data/inputs/` and put its path in the input.

If your cases are in another format, e.g. a CSV file, a short script can convert them. For example, for a file
`cases.csv` with the columns `question` and `answer`:

```python
import csv
import json

with open("cases.csv", newline="", encoding="utf-8") as f, open("data/dev.jsonl", "w", encoding="utf-8") as out:
    for n, row in enumerate(csv.DictReader(f), 1):
        case = {"id": f"dev-{n:03d}", "input": row["question"], "expected": row["answer"], "source": "public"}
        out.write(json.dumps(case, ensure_ascii=False) + "\n")
```

Also write `scorer_examples.jsonl`, with a right output and an almost right output for one dev case, e.g.

```
{"id": "dev-001", "output": "Tuesday 14:00", "expected_score": 1}
{"id": "dev-001", "output": "Tuesday 15:00", "expected_score": 0}
```

## 3. Wrap your code in predict and score

p3 calls two functions, and you can write each one as a few lines that call the code you already have.

First, in `system/predict.py`, write `predict(case)`. p3 passes it only the case's `id` and `input`, never the
expected answer. It must return the output and the cost of the model calls for that case in US dollars:

```python
from my_pipeline import answer   # your existing code

def predict(case):
    output, cost = answer(case["input"])
    return {"output": output, "cost_usd": cost}
```

To count the cost, add `cost += p3.cost_usd(response)` after each model call, as in "Cost" in
[README.md](README.md#cost). `predict` can also return other fields, e.g. the number of tokens, and p3 saves them on
the case's line of `predictions.jsonl`.

You can also write a `setup()` function in the same file, which p3 calls once before the first case, e.g. to load an
index.

Second, in `score.py` in the top folder, write `score(case, output)`. p3 passes it the whole case, including
`expected`. It must return a score from 0 to 1 and whether the output is correct:

```python
def score(case, output):
    correct = output == case["expected"]
    return {"score": 1.0 if correct else 0.0, "correct": correct}
```

If you want other metrics for the whole run, e.g. micro-F1, you can also write `extra_metrics(results)` in `score.py`.
The argument `results` is a list with one dictionary per case in the run. Each dictionary has the same fields as that
case's line in `predictions.jsonl`, including any other fields that your `score` function returned, e.g. `tp`, `fp` and
`fn`. Return a dictionary with one entry per metric. The key is the name you choose for the metric, and the value is its
number, e.g. `{"micro_f1": 0.68}`. p3 prints each entry under the mean score and saves the dictionary in
`runs/<run id>/extra_metrics.json`. p3 commits that file with the run. You can find an example in
[README.md](README.md).

## 4. Run your cases

Commit your work, then run your system on 20 dev cases:

```
uv run python -m p3 run --split dev --limit 20 --label "plain request"
```

Before the first case runs, p3 commits your code, so you can always find the code behind each line of `log.csv`.
After the last case, p3 adds these to your repository and commits them:

- `runs/<run id>/predictions.jsonl`, with one line per case: the input, the correct answer, your output, the score
  and the cost;
- one new line in `log.csv`, with the date, the commit, your label, the mean score and the cost;
- `runs/<run id>/extra_metrics.json`, if you wrote `extra_metrics` in `score.py`.

If you already keep `log.csv` by hand, you can keep your file. Change its first line to exactly

```
date,commit,label,split,cases,partial,mean_score,correct,cost_usd,note
```

and p3 adds its lines below yours. Your own lines have no run folder in `runs/`, so p3 skips them when it compares
runs. If you'd rather not change your file, rename it, e.g. to `log-old.csv`, and p3 starts a new `log.csv`.

## 5. Pack

```
uv run python -m p3 pack
```

p3 zips your last commit into `submission.zip`. Upload that file to Gradescope, and add your teammates to the
submission. Gradescope refuses uploads of 256 or more files or over 100 MB, so in that case p3 warns you and names the
folder with most of them.

If your Project 3 code is in a folder inside a larger repository, run p3 in that folder. p3 then commits and packs
only that folder.
