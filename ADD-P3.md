# Add p3 to your repository

If your team already has a repository with your data and your evaluation code, you can keep it and add p3 to it.
You don't need to make a new repository from our template. Follow the steps below in the top folder of your
project, which is the folder where you will run p3.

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

You can also write a `setup()` function in the same file, which p3 calls once before the first case, e.g. to load an
index.

Second, in `score.py` in the top folder, write `score(case, output)`. p3 passes it the whole case, including
`expected`. It must return a score from 0 to 1 and whether the output is correct:

```python
def score(case, output):
    correct = output == case["expected"]
    return {"score": 1.0 if correct else 0.0, "correct": correct}
```

## 4. Run

Commit your work, then run 20 dev cases:

```
uv run python -m p3 run --split dev --limit 20 --label "plain request"
```

p3 commits your code first, so the commit in `log.csv` is the code you ran. It then runs and scores each case, saves
the run in `runs/<run id>/predictions.jsonl`, adds a line to `log.csv`, and commits both.

If you already keep `log.csv` by hand, keep it, and make sure that its first line is exactly

```
date,commit,label,split,cases,partial,mean_score,correct,cost_usd,note
```

p3 adds its lines below yours, and it keeps your lines as they are. Your own lines have no run folder in `runs/`, so
p3 doesn't compare new runs with them. If your `log.csv` has a different first line, p3 ends the run with a message,
and you can either change the first line to the one above or rename your file, e.g. to `log-old.csv`.

## 5. Pack

```
uv run python -m p3 pack
```

p3 zips your last commit into `submission.zip`. Upload that file to Gradescope, and add your teammates to the
submission. Gradescope refuses uploads of 256 or more files or over 100 MB, so in that case p3 warns you and names the
folder with most of them.

If your Project 3 code is in a folder inside a larger repository, run p3 in that folder. p3 then commits and packs
only that folder.
