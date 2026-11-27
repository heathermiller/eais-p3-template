# Our Project 3 system

Replace this file with your own README. Keep the setup steps and the one command we should run to rerun your
comparison.

## Setup

1. Install [uv](https://docs.astral.sh/uv/) and git, and run `uv sync`.
2. Copy `.env.example` to `.env`, and put your API key in it.
3. Run `uv run python -m p3 doctor`.

## Models outside OpenAI

You call OpenAI models through the course app, with your own Project 3 token in `OPENAI_API_KEY`, and we pay for
those calls from your team budget. For a model outside OpenAI, your team uses its own OpenRouter key, and your team
pays OpenRouter, including OpenRouter's fee of 5.5% when you buy credits.

1. Make one OpenRouter key just for this project, and set a credit limit on it in your OpenRouter account. We can't
   check the limit, so please set it.
2. Put the key in `.env` as `OPENROUTER_API_KEY=...`. Keep keys only in `.env`, and never put them in Slack, the
   repository or Gradescope.
3. List every model your system calls at the end of `p3.toml`. For a model through OpenRouter, give the model slug,
   the one provider allowed and the quantization, so that we call the same provider when we rerun your code, e.g.:

   ```toml
   # Through the course app. We pay, from your team budget.
   [[models]]
   slug = "gpt-6.2-sol"
   via = "course"

   # Through OpenRouter. Your team pays, with your own key in OPENROUTER_API_KEY.
   [[models]]
   slug = "qwen/qwen3.6-35b-a3b"   # the model slug from OpenRouter's model page, never a "~" alias
   via = "openrouter"
   provider = "deepinfra"           # the one company that runs the model for you, so we use the same one in our rerun
   quantization = "fp8"             # the precision that company runs the model at
   ```

   In this example, Qwen is the company that made the model, and DeepInfra is the company that runs it, at 8-bit
   precision (fp8).
4. In `system/predict.py`, use `openrouter.provider_settings` and `openrouter.record` from p3 on each OpenRouter
   request, as described in the comment at the top of the file.

If a key may have leaked, delete it in your OpenRouter account and make a new one.

## Commands

Run these from the top folder of the repository. They need Python 3.10 or newer.

| Command | What it does |
|---|---|
| `python -m p3 run --split dev` | Commits your code, runs `predict` and `score` on each case, saves the run in `runs/`, adds a row to `log.csv` and commits both. Add `--limit 20` or `--ids dev-001 dev-002` for a partial run, `--label "<your change>"` for the version column and `--note "..."` for the note column. |
| `python -m p3 run --resume` | Finishes a run that stopped, e.g. after Ctrl-C, without running the finished cases again. |
| `python -m p3 scorer-check` | Runs `score.py` on the outputs in `scorer_examples.jsonl` and compares the scores with the ones you expect. |
| `python -m p3 freeze` | Checks the format of your cases, makes sure no case is in two sets, and saves and prints the hash of `data/test.jsonl`. |
| `python -m p3 check` | Checks your files, every row of `log.csv` with its run folder and commit, your saved inputs, and your frozen test set. |
| `python -m p3 pack` | Makes `submission.zip` with your files and your full git history, without `.env` and large inputs. |
| `python -m p3 doctor` | Checks Python, git, `p3.toml`, `.env` and your key. |

After a crash, you may find `runs/.p3.lock` still there. Make sure no p3 command is still running, delete the file,
and run `python -m p3 run --resume`.

If you use uv, start each command with `uv run`, e.g. `uv run python -m p3 run --split dev`. The file formats are on
the course page about Milestones 1 and 2.
