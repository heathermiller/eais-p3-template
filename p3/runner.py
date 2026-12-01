"""`python -m p3 run`: run your predict and score on each case, save the run, add a line to log.csv, and commit."""
import copy
import csv
import importlib
import importlib.util
import inspect
import json
import math
import os
import sys
import threading
import time
import traceback
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from pathlib import Path

from . import cases as case_files
from .common import (LOG, LOG_HEADER, PREDICT, SCORE, SPLITS, ZIP_NAME, P3Error, commit, git, guard, json_dumps,
                     key_values, refuse_tracked_env,
                     json_loads, lines_of, load_dotenv, plural, redact, remember_keys, require_repo, run_id_of, say,
                     some_ids, utc_now, warn_once)

STARTER_PREDICT = "write your system in system/predict.py"   # the text of the starter code's predict()
STARTER_SCORE = "write your scorer in score.py"
# The keys p3 writes on each line of predictions.jsonl. predict() and score() may return other keys, but not these.
OWN_KEYS = ("id", "input", "expected", "output", "score", "correct", "cost_usd", "error", "no_cost", "source",
            "predict_seconds", "score_cost_usd")


def check_cost(cost, fn):
    """Raises ValueError unless cost is a number of US dollars, 0 or more."""
    if isinstance(cost, bool) or not isinstance(cost, (int, float)) or not 0 <= cost < math.inf:
        raise ValueError(f"{fn}() returned cost_usd {cost!r}; it must be a number of US dollars, 0 or more")


def extra_fields(r, fn, rel, skip):
    """The keys of r other than `skip` and OWN_KEYS whose values we can save as JSON. Warns once about own keys."""
    out = {}
    for k, v in r.items():
        if not isinstance(k, str) or k in skip:
            continue
        if k in OWN_KEYS:
            warn_once(f"{fn} own key", f'  Warning: {fn}() returned "{k}", which p3 already writes on each line of '
                                       f'predictions.jsonl, so we left it out. Give it another name in {rel}.')
            continue
        try:
            json_dumps(v)
        except (TypeError, ValueError, RecursionError):
            continue
        out[k] = copy.deepcopy(v)
    return out


# ---- your code --------------------------------------------------------------------------------------------------

def short_error(e):
    tb = traceback.extract_tb(e.__traceback__)
    where = f" ({Path(tb[-1].filename).name} line {tb[-1].lineno})" if tb else ""
    return redact(f"{type(e).__name__}: {e}{where}")[:600]


def load_function(root, rel, name, starter, what):
    path = (Path(root) / rel).resolve()
    if not path.is_file():
        raise P3Error(f"Problem: {rel} is missing. Write your {name}() function in it, then run again.")
    for d in (str(Path(root).resolve()), str(path.parent)):
        if d not in sys.path:
            sys.path.insert(0, d)
    try:
        if (path.parent / "__init__.py").is_file() and path.parent.parent == Path(root).resolve():
            module = importlib.import_module(f"{path.parent.name}.{path.stem}")  # relative imports work
        else:
            spec = importlib.util.spec_from_file_location(f"p3_team_{path.stem}", path)
            module = importlib.util.module_from_spec(spec)
            sys.modules[spec.name] = module
            spec.loader.exec_module(module)
    except Exception as e:  # an error in the team's code while we import it
        raise P3Error(f"Problem: we can't load {rel}: {short_error(e)}") from None
    fn = getattr(module, name, None)
    if not callable(fn):
        raise P3Error(f"Problem: {rel} has no {name}() function. Write it, then run again.")
    try:
        if starter in inspect.getsource(fn):
            raise P3Error(f"Problem: {rel} still has the empty {name}() from the starter code. Write your {what}, "
                          f"then run again.")
    except (OSError, TypeError):
        pass
    return module


class Scorer:
    def __init__(self, module):
        self.module = module

    def score(self, case, output):
        """{"score", "correct"} from your score(), its "cost_usd" if it returns one, plus the other keys it returns
        that we can save as JSON; raises ValueError for a result in the wrong form."""
        r = self.module.score(copy.deepcopy(case), copy.deepcopy(output))
        if not isinstance(r, dict) or "score" not in r or "correct" not in r:
            raise ValueError(f'score() must return {{"score": 0 to 1, "correct": True or False}}, not {r!r:.200}')
        s, c = r["score"], r["correct"]
        if isinstance(s, bool) or not isinstance(s, (int, float)) or math.isnan(s) or not 0 <= s <= 1:
            raise ValueError(f"score() returned score {s!r}; it must be a number from 0 to 1")
        if not isinstance(c, bool):
            raise ValueError(f"score() returned correct {c!r}; it must be True or False")
        out = {"score": float(s), "correct": c}
        if "cost_usd" in r:
            check_cost(r["cost_usd"], "score")
            out["cost_usd"] = float(r["cost_usd"])
        out.update(extra_fields(r, "score", SCORE, ("score", "correct", "cost_usd")))
        return out


def extra_metrics(module, results):
    """The dict from your extra_metrics(results) in score.py, or None if there is none or it went wrong."""
    fn = getattr(module, "extra_metrics", None)
    if not callable(fn):
        return None
    try:
        r = fn(copy.deepcopy(results))
    except Exception as e:  # the team's code
        say(f"  Warning: extra_metrics() in score.py raised an error, so we saved no extra metrics: {short_error(e)}")
        return None
    try:
        if not isinstance(r, dict) or not all(isinstance(k, str) for k in r):
            raise ValueError
        json_dumps(r)
    except (TypeError, ValueError, RecursionError):
        say(f'  Warning: extra_metrics() in score.py must return a dict of names and JSON values, e.g. '
            f'{{"micro_f1": 0.68}}, not {r!r:.200}. We saved no extra metrics.')
        return None
    return r


def one_case(predict, scorer, case):
    """The line of predictions.jsonl for one case. An error in predict or score gives the case a score of 0."""
    line = {"id": case["id"], "input": case["input"], "expected": case["expected"], "output": None, "score": 0.0,
            "correct": False, "cost_usd": 0.0}
    if "source" in case:
        line["source"] = case["source"]
    try:
        started = time.perf_counter()
        try:
            p = predict({"id": case["id"], "input": copy.deepcopy(case["input"])})  # never the expected answer
        finally:
            line["predict_seconds"] = round(time.perf_counter() - started, 3)
        if not isinstance(p, dict) or "output" not in p:
            raise ValueError(f'predict() must return {{"output": ..., "cost_usd": ...}}, not {p!r:.200}')
        cost = p.get("cost_usd", 0.0)
        check_cost(cost, "predict")
        json_dumps(p["output"])
        line["output"], line["cost_usd"] = copy.deepcopy(p["output"]), float(cost)
        if not cost:
            line["no_cost"] = "zero" if "cost_usd" in p else "missing"
        from_predict = extra_fields(p, "predict", PREDICT, ("output", "cost_usd"))
        line.update(from_predict)
    except Exception as e:
        line["error"] = "predict: " + short_error(e)
        return line
    try:
        r = scorer.score(case, line["output"])
        for k in r:
            if k in from_predict:
                warn_once("both", f'  Warning: predict() and score() both returned "{k}", so we kept the value from '
                                  f'score().')
        score_cost = r.pop("cost_usd", 0.0)
        line.update(r)
        if score_cost > 0:
            line["cost_usd"] += score_cost
            line["score_cost_usd"] = score_cost
    except Exception as e:
        line["error"] = "score: " + short_error(e)
    return line


# ---- log.csv ----------------------------------------------------------------------------------------------------

def read_log(root):
    """The rows of log.csv as dicts; [] if there is no log.csv. Raises P3Error if its first line isn't our header."""
    path = Path(root) / LOG
    if not path.is_file() or not path.read_bytes().strip():
        return []
    with open(path, newline="", encoding="utf-8-sig") as f:
        rows = list(csv.reader(f))
    if rows[0] != LOG_HEADER:
        raise P3Error(f"Problem: the first line of log.csv must be exactly\n  {','.join(LOG_HEADER)}\nFix the first "
                      f"line, or rename your log.csv (e.g. to log-old.csv) so that we start a new one, then run again.")
    return [dict(zip(LOG_HEADER, r)) for r in rows[1:] if any(c.strip() for c in r)]


def append_log(root, row):
    path = Path(root) / LOG
    new = not path.is_file() or not path.read_bytes().strip()
    if not new and not path.read_bytes().endswith(b"\n"):
        with open(path, "ab") as f:
            f.write(b"\n")
    with open(path, "w" if new else "a", newline="", encoding="utf-8") as f:
        w = csv.writer(f, lineterminator="\n")
        if new:
            w.writerow(LOG_HEADER)
        w.writerow([row[k] for k in LOG_HEADER])


def number(x, places):
    text = f"{x:.{places}f}".rstrip("0").rstrip(".")
    return text if text not in ("", "-0") else "0"


def read_scores(path):
    """{id: score} from a predictions.jsonl, or None if we can't read it."""
    try:
        out = {}
        for line in lines_of(Path(path).read_text(encoding="utf-8")):
            if line.strip():
                d = json_loads(line)
                out[d["id"]] = float(d["score"])
        return out
    except (OSError, ValueError, KeyError, TypeError):
        return None


def previous_same_cases(root, rows, split, ids):
    """(row, {id: score}) of the newest earlier run in log.csv on the same split and the same cases, or None. Rows
    without a run folder (e.g. lines you wrote by hand) don't count."""
    for r in reversed(rows):
        if r.get("split") != split:
            continue
        scores = read_scores(Path(root) / "runs" / run_id_of(r.get("date")) / "predictions.jsonl")
        if scores is not None and set(scores) == set(ids):
            return r, scores
    return None


def same_code(root, a, b):
    """True if commits a and b have the same files, apart from runs/ and log.csv."""
    if not a:
        return False
    return git(root, "diff", "--quiet", a, b, "--", ".", ":(exclude)runs", f":(exclude){LOG}",
               check=False).returncode == 0


# ---- p3 run -----------------------------------------------------------------------------------------------------

def duration(seconds):
    s = int(round(seconds))
    if s < 60:
        return f"{s} s"
    if s < 3600:
        return f"{s // 60} min {s % 60} s"
    return f"{s // 3600} h {s % 3600 // 60} min"


def shown(value):
    """A value from extra_metrics() as we print it: numbers like the mean score, anything else as JSON."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return number(value, 2)
    return json_dumps(value)


def money(x):
    return f"${x:.2f}" if x == 0 or x >= 0.01 else f"${x:.4f}"


def new_run_id(root):
    while True:
        started = utc_now()
        run_id = started.strftime("%Y-%m-%dT%H-%M-%S")
        if not (Path(root) / "runs" / run_id).exists():
            return run_id, started
        time.sleep(0.5)


def choose(all_cases, limit, ids, split):
    if ids:
        by_id = {str(c["id"]): c for c in all_cases}
        unknown = [i for i in ids if i not in by_id]
        if unknown:
            raise P3Error(f"Problem: these ids aren't in data/{split}.jsonl: {', '.join(unknown)}.")
        chosen = [by_id[i] for i in dict.fromkeys(ids)]
    else:
        chosen = list(all_cases)
    if limit is not None:
        if limit < 1:
            raise P3Error("Problem: --limit must be at least 1.")
        chosen = chosen[:limit]
    return chosen


def run(split="dev", limit=None, ids=None, label="simple version", note="", workers=1):
    root = Path.cwd()
    if split not in SPLITS:
        raise P3Error(f"Problem: --split must be one of {', '.join(SPLITS)}.")
    if workers < 1:
        raise P3Error("Problem: --workers must be at least 1.")
    load_dotenv(root)
    remember_keys(root)
    require_repo(root)
    predict_module = load_function(root, PREDICT, "predict", STARTER_PREDICT, "predict")
    scorer = Scorer(load_function(root, SCORE, "score", STARTER_SCORE, "score"))
    all_cases, dev_by_id = case_files.read_all(root, split)
    chosen = choose(all_cases, limit, ids, split)
    examples_cost = case_files.check_scorer_examples(root, dev_by_id, scorer)  # we add it to the run's cost
    rows = read_log(root)
    refuse_tracked_env(root, "run again")
    for name, value in (("--label", label), ("--note", note)):
        for key, where in key_values(root).items():
            if key in value:
                raise P3Error(f"Problem: your {name} contains {where}. We write {name} into log.csv and a commit "
                              f"message, so write it without the key, then run again.")
    for rel in ("runs/p3-check/predictions.jsonl", LOG):
        if git(root, "check-ignore", "-q", rel, check=False).returncode == 0:
            what = "runs/" if rel.startswith("runs/") else LOG
            raise P3Error(f"Problem: your .gitignore lists {what}, so we can't commit your runs. Remove {what} from "
                          f".gitignore, then run again.")

    # We never commit submission.zip. We name it only if .gitignore doesn't, because git add refuses to name an
    # ignored file.
    ignored = git(root, "check-ignore", "-q", ZIP_NAME, check=False).returncode == 0
    code_commit = commit(root, ["."] + ([] if ignored else [f":(exclude){ZIP_NAME}"]),
                         f"p3 run --split {split}: {label}")
    run_id, started = new_run_id(root)
    partial = len(chosen) < len(all_cases)
    if not partial:
        what = f"all {plural(len(chosen), 'case')}"
    elif ids:
        what = f"{len(chosen):,} of {plural(len(all_cases), 'case')}, chosen with --ids (partial)"
    else:
        what = f"first {len(chosen):,} of {plural(len(all_cases), 'case')} (partial)"
    say(f"Run {run_id}, {split}, {what}")

    if callable(getattr(predict_module, "setup", None)):
        try:
            predict_module.setup()
        except Exception as e:
            raise P3Error(f"Problem: setup() in {PREDICT} raised an error, so we didn't run any case: "
                          f"{short_error(e)}") from None
    run_dir = root / "runs" / run_id
    run_dir.mkdir(parents=True)
    t0 = time.monotonic()
    lines = execute(predict_module.predict, scorer, chosen, run_dir, workers)
    seconds = time.monotonic() - t0
    saved = [{k: v for k, v in line.items() if k != "no_cost"} for line in lines]
    with open(run_dir / "predictions.jsonl", "w", encoding="utf-8", newline="\n") as f:  # in case order
        for line in saved:
            f.write(json_dumps(line) + "\n")

    n = len(lines)
    mean = sum(x["score"] for x in lines) / n
    correct = sum(1 for x in lines if x["correct"])
    cost = sum(x["cost_usd"] for x in lines) + examples_cost
    say(f"  {n:,} of {plural(n, 'case')} done in {duration(seconds)}")
    say(f"  Mean score {number(mean, 2)}, {correct:,} of {n:,} correct")
    extra = extra_metrics(scorer.module, saved)
    run_files = [f"runs/{run_id}/predictions.jsonl"]
    if extra is not None:
        with open(run_dir / "extra_metrics.json", "w", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(extra, indent=2, ensure_ascii=False, allow_nan=False) + "\n")
        run_files.append(f"runs/{run_id}/extra_metrics.json")
        if extra:
            say("  Extra metrics: " + ", ".join(f"{k} {shown(v)}" for k, v in extra.items()))
    say(f"  Cost {money(cost)}")
    for kind, where in (("predict", "predict"), ("score", "score.py")):
        bad = [x for x in lines if x.get("error", "").startswith(kind + ":")]
        if bad:
            say(f"  {plural(len(bad), 'case')} raised an error in {where} and scored 0: "
                f"{some_ids([x['id'] for x in bad])}.")
            say(f"  The first error, for {bad[0]['id']}: {bad[0]['error'][len(kind) + 2:]}")
    ran = [x for x in lines if not x.get("error", "").startswith("predict:")]
    no_cost = [x["id"] for x in ran if x.get("no_cost") == "missing"]
    if ran and all(x.get("no_cost") for x in ran):
        say(f"  Warning: predict returned no cost for {len(ran):,} of {plural(n, 'case')}. Add cost += "
            f'p3.cost_usd(response) after each model call. See "Cost" in README.md.')
    elif no_cost:
        say(f"  Warning: predict returned no cost_usd for {plural(len(no_cost), 'case')}, so we counted their cost "
            f"as 0.")
    prev = previous_same_cases(root, rows, split, [x["id"] for x in lines])
    if prev:
        r, old = prev
        changed = [x["id"] for x in lines if old[x["id"]] != x["score"]]
        same = "same code" if same_code(root, r.get("commit", "").strip(), code_commit) else "different code"
        if changed:
            say(f"  Compared with run {run_id_of(r['date'])} ({same}, same cases): {plural(len(changed), 'case')} "
                f"scored differently, {some_ids(changed, 30)}.")
        else:
            say(f"  Compared with run {run_id_of(r['date'])} ({same}, same cases): every case scored the same.")

    guard(root, run_files)  # before we change log.csv
    append_log(root, {"date": started.strftime("%Y-%m-%dT%H:%M:%SZ"), "commit": code_commit, "label": label,
                      "split": split, "cases": str(n), "partial": "yes" if partial else "no",
                      "mean_score": number(mean, 4), "correct": str(correct), "cost_usd": number(cost, 6),
                      "note": note})
    results = commit(root, [f"runs/{run_id}", LOG], f"p3 run {run_id}: results")
    say(f"Saved the run in runs/{run_id}/, added a line to log.csv, and committed both (commit {results[:7]}).")
    return 0


def execute(predict, scorer, chosen, run_dir, workers):
    """Run every case, `workers` at a time. We write each finished case to predictions.jsonl at once, so after
    Ctrl-C you keep the cases that finished."""
    results = {}
    lock = threading.Lock()
    tty = sys.stdout.isatty()
    last = [time.monotonic()]
    out = open(run_dir / "predictions.jsonl", "a", encoding="utf-8", newline="\n")

    def task(case):
        line = one_case(predict, scorer, case)
        try:
            text = json_dumps(line)
        except ValueError:  # e.g. NaN in the output
            line.update(output=None, score=0.0, correct=False, error="predict: we can't save the output as JSON")
            text = json_dumps(line)
        with lock:
            out.write(text + "\n")
            out.flush()
            results[case["id"]] = line
            now = time.monotonic()
            if tty or now - last[0] > 30:
                last[0] = now
                text = f"  {len(results):,} of {len(chosen):,} cases done"
                print(("\r" + text) if tty else text, end="" if tty else "\n", flush=True)

    pool = ThreadPoolExecutor(max_workers=workers)
    try:
        pending = {pool.submit(task, c) for c in chosen}
        while pending:  # a short wait, so that Ctrl-C works on Windows too
            finished, pending = wait(pending, timeout=0.5, return_when=FIRST_COMPLETED)
            for f in finished:
                f.result()
    except KeyboardInterrupt:
        pool.shutdown(wait=False, cancel_futures=True)
        with lock:
            out.close()
            say(f"\nStopped after {len(results):,} of {len(chosen):,} cases. The finished cases are in "
                f"{run_dir.name}/predictions.jsonl in runs/. We didn't add a line to log.csv or commit anything for "
                f"this run, so delete the folder runs/{run_dir.name}/ before your next run.")
        os._exit(130)
    pool.shutdown()
    out.close()
    if tty:
        print("\r" + " " * 60 + "\r", end="", flush=True)
    return [results[c["id"]] for c in chosen]
