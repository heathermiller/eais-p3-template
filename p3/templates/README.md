# Our Project 3 system

Replace this file with your own README. Keep the setup steps and the one command we should run to rerun your
comparison.

## Setup

1. Install [uv](https://docs.astral.sh/uv/) and git, and run `uv sync`.
2. Copy `.env.example` to `.env`, and put your API key in it.
3. Run `uv run python -m p3 doctor`.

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
