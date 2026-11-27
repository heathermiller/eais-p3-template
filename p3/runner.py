"""`p3 run` and `p3 scorer-check`: call the team's predict and score functions and save the results."""
import copy
import csv
import importlib
import io
import importlib.util
import json
import math
import os
import platform
import re
import shlex
import shutil
import subprocess
import sys
import threading
import time
import traceback
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from pathlib import Path

from . import __version__
from . import gitops
from . import openrouter
from .cases import load_cases, load_scorer_examples, require_cases
from .common import (FROZEN_SPLITS, atomic_write_bytes, LOG_HEADER, LOG_HEADER_V1, LOG_HEADERS, SCORE_TOLERANCE,
                     SPLITS, Lock, P3Error, clean_line, json_dumps, json_loads, load_config, load_dotenv,
                     model_column, name_problem, physical_lines, providers_cell, read_json, read_jsonl, redact,
                     require_root, say, scores_differ,
                     sha256_file, unlisted_slugs, utc_now, utc_text, warn, write_json)

DATA_FILES = ("data/dev.jsonl", "data/test.jsonl", "data/test2.jsonl", "data/manifest.jsonl",
              "scorer_examples.jsonl")
UNFINISHED = ("running", "interrupted")
SAVED_INVALID = ("{path} has an OpenRouter call with a slug or a provider that we can't save (it looks like a key, or "
                 "it isn't a plain name), so we saved it as \"invalid\"")
RUN_ID_SAFE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


def safe_run_id(run_id):
    return isinstance(run_id, str) and bool(RUN_ID_SAFE.match(run_id)) and ".." not in run_id


# ---- loading the team's code ------------------------------------------------------------------------------------

def load_module(root, rel, purpose):
    path = (Path(root) / rel).resolve()
    if not path.is_file():
        raise P3Error(f"{rel} is missing ({purpose})")
    for d in (str(path.parent), str(Path(root).resolve())):
        if d not in sys.path:
            sys.path.insert(0, d)
    try:
        if (path.parent / "__init__.py").is_file() and path.parent.parent == Path(root).resolve():
            return importlib.import_module(f"{path.parent.name}.{path.stem}")  # relative imports work
        name = f"p3_team_{path.stem}"
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
        return module
    except Exception as e:  # SyntaxError, ImportError, or an error in code that runs at import
        raise P3Error(f"can't load {rel}: {short_error(e)}") from None


def command_words(cmd):
    """A list of words as it is; a string split like a shell command line."""
    if isinstance(cmd, list):
        return cmd
    return shlex.split(cmd, posix=os.name != "nt")


class System:
    """The team's predict: a Python function, or a command that reads JSON and writes JSON."""

    def __init__(self, root, cfg):
        self.root, self.cfg = Path(root), cfg
        self.command = cfg["command"]
        if self.command:
            self.words = command_words(self.command)
            self.module = None
        else:
            self.module = load_module(root, cfg["predict"], "it holds your predict(case) function")
            if not callable(getattr(self.module, "predict", None)):
                raise P3Error(f"{cfg['predict']} has no predict(case) function")

    def setup(self):
        if self.command:
            if self.cfg["setup_command"]:
                r = subprocess.run(command_words(self.cfg["setup_command"]), cwd=self.root)
                if r.returncode != 0:
                    raise RuntimeError(f"setup_command failed with exit code {r.returncode}")
        elif callable(getattr(self.module, "setup", None)):
            self.module.setup()

    def predict(self, case):
        if not self.command:
            return self.module.predict(case)
        r = subprocess.run(self.words, cwd=self.root, input=json.dumps(case, ensure_ascii=False),
                           capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=self.cfg["timeout_s"])
        if r.returncode != 0:
            tail = (r.stderr or "").strip().splitlines()[-5:]
            raise RuntimeError(redact(f"command exited with code {r.returncode}: " + " | ".join(tail)))
        text = r.stdout.strip()
        try:
            return json_loads(text)
        except ValueError:
            lines = [ln for ln in text.splitlines() if ln.strip()]
            try:
                return json_loads(lines[-1]) if lines else None
            except ValueError:
                raise RuntimeError("the command's standard output isn't JSON; print debugging text to standard "
                                   "error instead") from None


class Scorer:
    def __init__(self, root, cfg):
        self.module = load_module(root, cfg["score"], "it holds your score(case, output) function")
        if not callable(getattr(self.module, "score", None)):
            raise P3Error(f"{cfg['score']} has no score(case, output) function")
        self.name = cfg["score"]

    def score(self, case, output):
        """{"score", "correct"} from the team's score(); raises ValueError for a result in the wrong format."""
        r = self.module.score(copy.deepcopy(case), copy.deepcopy(output))
        if not isinstance(r, dict) or "score" not in r or "correct" not in r:
            raise ValueError(f"score() must return {{\"score\": 0..1, \"correct\": true/false}}, not {r!r:.200}")
        s, c = r["score"], r["correct"]
        if isinstance(s, bool) or not isinstance(s, (int, float)) or math.isnan(s) or not (0 <= s <= 1):
            raise ValueError(f"score() returned score {s!r}; it must be a number from 0 to 1")
        if not isinstance(c, bool):
            raise ValueError(f"score() returned correct {c!r}; it must be true or false")
        return {"score": float(s), "correct": c}


def for_predict(case):
    """Only the id and the input, so predict can't read the correct answer or other notes by mistake."""
    return {"id": case["id"], "input": copy.deepcopy(case["input"])}


def check_prediction(p):
    if not isinstance(p, dict) or "output" not in p:
        raise ValueError(f"predict() must return {{\"output\": ..., \"cost_usd\": ...}}, not {p!r:.200}")
    cost = p.get("cost_usd")
    if isinstance(cost, bool) or not isinstance(cost, (int, float)) or math.isnan(cost) or not 0 <= cost < math.inf:
        raise ValueError(f"predict() returned cost_usd {cost!r}; it must be a number of US dollars, 0 or more")
    try:
        json_dumps(p["output"])
    except (TypeError, ValueError):
        raise ValueError("predict() returned an output that can't be saved as JSON (or that holds NaN or "
                         "Infinity)") from None
    providers = p.get("providers", [])
    shape = ('it must be a list like [{"slug": "qwen/qwen3.6-35b-a3b", "provider": "DeepInfra"}], one entry per '
             'OpenRouter call')
    if not (isinstance(providers, list) and all(isinstance(c, dict) for c in providers)):
        raise ValueError(f"predict() returned providers in the wrong form; {shape}")
    for n, c in enumerate(providers, 1):
        for k in ("slug", "provider"):
            problem = "is missing" if k not in c else name_problem(c[k])
            if problem:
                raise ValueError(f"predict() returned providers entry {n}: {k} {problem}")


def one_case(system, scorer, case):
    """(prediction line, score entry) for one case. Errors become a score of 0, with the message saved."""
    t0 = time.monotonic()
    line = {"id": case["id"], "output": None, "cost_usd": 0.0, "providers": []}
    error, output, cost, returned = None, None, 0.0, []
    with openrouter.collect() as calls:  # the OpenRouter calls that predict saves with openrouter.record()
        try:
            p = system.predict(for_predict(case))
            check_prediction(p)
            output, cost = copy.deepcopy(p["output"]), float(p["cost_usd"])
            returned = [{"slug": c["slug"], "provider": c["provider"]} for c in p.get("providers", [])]
        except Exception as e:
            error = e
    # The case is finished now, so a late record() from a thread can't change `calls` any more.
    line["providers"] = list(calls)
    line["latency_s"] = round(time.monotonic() - t0, 3)
    if error is not None:
        line["error"] = short_error(error)
        return line, {"score": 0.0, "correct": False, "error": "predict failed"}
    line["output"], line["cost_usd"] = output, cost
    line["providers"] += returned
    try:
        s = scorer.score(case, line["output"])
    except Exception as e:
        return line, {"score": 0.0, "correct": False, "error": f"score failed: {short_error(e)}"}
    return line, s


def short_error(e):
    tb = traceback.extract_tb(e.__traceback__)
    where = f" ({Path(tb[-1].filename).name} line {tb[-1].lineno})" if tb else ""
    return redact(f"{type(e).__name__}: {e}{where}")[:600]


# ---- the log ----------------------------------------------------------------------------------------------------

BOM = "\ufeff"


def log_records(data):
    """[(line number, cells, raw text)] for each record of log.csv bytes, from one csv reader. The raw text is the
    exact text of the record, with its line end and any byte order mark, so `raw.encode("utf-8", "surrogateescape")`
    gives back its bytes. Raises P3Error if the csv module can't read the file."""
    text = data.decode("utf-8", errors="surrogateescape")
    consumed = []

    def lines():  # the csv reader asks for one line at a time, so we know which lines make up each record
        for line in io.StringIO(text, newline=""):   # splits at \n, \r\n and \r, and keeps the line ends
            start = not consumed
            consumed.append(line)
            # A byte order mark at the start of a record (the file's, or one a git merge copied into the middle)
            # isn't part of the first value, and the reader must see a quote right after it as an opening quote.
            yield line[len(BOM):] if start and line.startswith(BOM) else line
    reader = csv.reader(lines(), strict=True)
    out = []
    try:
        for cells in reader:
            out.append((reader.line_num, cells, "".join(consumed)))
            consumed.clear()
    except csv.Error as e:
        raise P3Error(f"log.csv line {reader.line_num}: we can't read it ({e}); a value that starts with \" "
                      f"must end with \"") from None
    if consumed and out:   # text after the last record that the reader didn't count as one, e.g. a lone line end
        n, cells, raw = out[-1]
        out[-1] = (n, cells, raw + "".join(consumed))
    return out


def header_cells(cells):
    """`cells` without a byte order mark at the start, if they are the old or the new header; else None."""
    if cells and cells[0].startswith(BOM):
        cells = [cells[0][len(BOM):]] + cells[1:]
    return cells if cells in LOG_HEADERS else None


def read_log_raw(root):
    """(header, [(line number, cells)]) from log.csv; ([], []) if it doesn't exist or is empty. Records after the
    first that equal the old or the new header (a git merge can leave one) aren't rows."""
    path = Path(root) / "log.csv"
    if not path.is_file():
        return [], []
    records = log_records(path.read_bytes())
    if not records:
        return [], []
    first = records[0][1]
    header = header_cells(first) or ([first[0].lstrip(BOM)] + first[1:] if first else first)
    if header in LOG_HEADERS and any(header_cells(c) == LOG_HEADER for _, c, _ in records):
        header = LOG_HEADER  # e.g. a merge kept the old first line and the new one
    return header, [(n, c) for n, c, _ in records[1:] if any(x.strip() for x in c) and header_cells(c) is None]


def extra_header_lines(root):
    """Line numbers of the header records after the first in log.csv, which a git merge can leave there."""
    path = Path(root) / "log.csv"
    if not path.is_file():
        return []
    try:
        records = log_records(path.read_bytes())
    except P3Error:
        return []
    return [n for n, c, _ in records[1:] if header_cells(c)]


def read_log(root):
    """(header, rows as dicts) from log.csv; ([], []) if it doesn't exist."""
    header, rows = read_log_raw(root)
    return header, [dict(zip(header, c)) for _, c in rows]


def check_log_header(root):
    path = Path(root) / "log.csv"
    header, _ = read_log_raw(root)
    if path.is_file() and header and header not in LOG_HEADERS:
        raise P3Error("the first line of log.csv must be exactly:\n  " + ",".join(LOG_HEADER))


def append_log(root, row):
    """Add a row to log.csv. A log.csv from before the providers column gets the new first line; we keep its rows
    as they are, and read their missing providers value as empty. We also remove header lines after the first,
    which a git merge of an old and a new log.csv can leave. All other lines stay byte for byte."""
    check_log_header(root)
    path = Path(root) / "log.csv"
    header, _ = read_log_raw(root)
    data = path.read_bytes() if header else b""
    end = "\n"
    if data:
        data = canonical_header(data)
        first = log_records(data)[0][2]
        end = first[len(first.rstrip("\r\n")):] or "\n"   # new rows get the line end of the first line
    if data and not data.endswith((b"\n", b"\r")):  # make sure the file ends with a line end before we add a row
        data += end.encode()
    new = ([] if header else [LOG_HEADER]) + [[row[k] for k in LOG_HEADER]]
    atomic_write_bytes(path, data + "".join(csv_record(cells, end) for cells in new).encode("utf-8"))


def csv_record(cells, end):
    """One CSV record ending in `end`. We write it with \\r\\n first, so the csv module quotes every value with \\r
    or \\n in it on every Python version, and then put `end` in place of that last \\r\\n only."""
    out = io.StringIO()
    csv.writer(out, lineterminator="\r\n").writerow(cells)
    return out.getvalue()[:-2] + end


def canonical_header(data):
    """log.csv bytes with the current header as the first record and no other header records. We find the records
    with the same csv reader as read_log_raw, and every other record keeps its bytes, including its line end."""
    records = log_records(data)
    if not records:
        return data
    first = records[0][2]
    bom = BOM if first.startswith(BOM) else ""
    end = first[len(first.rstrip("\r\n")):] or "\n"
    rest = "".join(raw for _, cells, raw in records[1:] if not header_cells(cells))
    return (bom + ",".join(LOG_HEADER) + end + rest).encode("utf-8", errors="surrogateescape")


def fmt_number(x, places):
    text = f"{x:.{places}f}".rstrip("0").rstrip(".")
    return text if text not in ("", "-0") else "0"


# ---- p3 run -----------------------------------------------------------------------------------------------------

def data_hashes(root, score_file):
    out = {}
    for rel in (*DATA_FILES, score_file):
        f = Path(root) / rel
        if f.is_file():
            out[rel] = sha256_file(f)
    return out


def new_run_id(root, split):
    while True:
        started = utc_now()
        run_id = started.strftime("%Y%m%d-%H%M%S") + f"-{split}"
        if not (Path(root) / "runs" / run_id).exists():
            return run_id, started
        time.sleep(0.5)


def read_meta(run_dir):
    try:
        meta = read_json(Path(run_dir) / "meta.json")
    except (OSError, ValueError):
        return None
    return meta if isinstance(meta, dict) else None


def pending_runs(root):
    """Run folders written by p3 that aren't finished and committed: [(run_id, meta)], newest first.

    That is a run that stopped (status running or interrupted), or a run whose cases are all done but whose log
    row or results commit is missing."""
    runs = Path(root) / "runs"
    if not runs.is_dir():
        return []
    _, rows = read_log(root)
    logged = {r.get("run_id") for r in rows}
    dirty = {p.split("/")[1] for p in gitops.dirty_paths(root, ["runs"]) if p.count("/") >= 2}
    out = []
    for d in sorted(runs.iterdir(), reverse=True):
        if d.is_dir() and safe_run_id(d.name):
            meta = read_meta(d)
            if not meta or meta.get("run_id") != d.name:
                continue
            status = meta.get("status")
            if status in UNFINISHED or (status == "done" and (d.name not in logged or d.name in dirty)):
                out.append((d.name, meta))
    return out


def find_unfinished(root, run_id):
    if run_id != "latest":
        if not safe_run_id(run_id):
            raise P3Error(f"{run_id!r} isn't a run id, e.g. 20261202-101500-dev")
        for rid, meta in pending_runs(root):
            if rid == run_id:
                return meta
        if read_meta(Path(root) / "runs" / run_id) is None:
            raise P3Error(f"runs/{run_id}/meta.json doesn't exist or isn't valid JSON")
        raise P3Error(f"run {run_id} is finished already; start a new run instead")
    pending = pending_runs(root)
    if not pending:
        raise P3Error("there is no unfinished run to resume")
    return pending[0][1]


def select_cases(cases, limit, ids):
    if ids:
        by_id = {c["id"]: c for c in cases}
        unknown = [i for i in ids if i not in by_id]
        if unknown:
            raise P3Error("these ids aren't in the split: " + ", ".join(unknown))
        chosen = [by_id[i] for i in dict.fromkeys(ids)]
    else:
        chosen = list(cases)
    if limit is not None:
        if limit < 1:
            raise P3Error("--limit must be at least 1")
        chosen = chosen[:limit]
    return chosen


def frozen_changes(root, cfg):
    """{split: reason} for frozen test sets that changed after the freeze, or are missing."""
    out = {}
    for split in FROZEN_SPLITS:
        frozen = cfg.get(f"frozen_{split}_sha256") or ""
        if not frozen:
            continue
        f = Path(root) / "data" / f"{split}.jsonl"
        if not f.is_file():
            out[split] = "is missing"
        elif sha256_file(f) != frozen:
            out[split] = "changed after you froze it"
    return out


def restore_command(root, split):
    """The git command that brings back the frozen version of data/<split>.jsonl."""
    rel = f"data/{split}.jsonl"
    r = gitops.git(root, "log", "-1", "--format=%H", "--grep=^p3 freeze", "--", rel, check=False)
    sha = r.stdout.strip() if r.returncode == 0 else ""
    return f"git checkout {sha[:12] or 'HEAD'} -- {rel}"


def read_predictions(path):
    """{id: line} for the cases an interrupted run finished without an error.

    A last line cut off in the middle (a crash while writing) is removed, with a warning. Any other line we can't
    read stops the resume, because we never drop results silently."""
    path = Path(path)
    if not path.is_file():
        return {}
    data = path.read_bytes()
    lines = physical_lines(data.decode("utf-8", errors="replace"))
    if lines and data and not data.endswith(b"\n"):
        try:
            json_loads(lines[-1])
            with open(path, "ab") as f:  # a complete last line without its line end: add it before we append
                f.write(b"\n")
        except ValueError:
            keep = data[:data.rfind(b"\n") + 1]
            path.write_bytes(keep)
            warn(f"removed the last line of {path.parent.name}/predictions.jsonl, which was cut off in a crash")
            lines = lines[:-1]
    done, bad = {}, []
    for n, text in enumerate(lines, 1):
        if not text.strip():
            continue
        try:
            line = json_loads(text)
        except ValueError:
            bad.append(n)
            continue
        if not isinstance(line, dict) or not isinstance(line.get("id"), str) or "output" not in line:
            bad.append(n)
        elif "error" not in line:
            line, changed = clean_line(line)
            if changed:
                warn(SAVED_INVALID.format(path=f"runs/{path.parent.name}/predictions.jsonl"))
            done[line["id"]] = line
    if bad:
        raise P3Error(f"runs/{path.parent.name}/predictions.jsonl has lines we can't read: "
                      f"{', '.join(map(str, bad))}. Fix or delete them, then resume again.")
    return done


def run(split=None, limit=None, ids=None, workers=None, resume=None, label=None, note=""):
    root = require_root()
    cfg = load_config(root)
    gitops.require_top(root)
    if resume and (split or limit is not None or ids):
        raise P3Error("--resume finishes a run with its own cases and split; don't add --split, --limit or --ids")
    with Lock(root, "run") as lock:
        load_dotenv(root)
        if resume:
            return resume_run(root, cfg, resume, workers, lock)
        return new_run(root, cfg, split or "dev", limit, ids, workers, label, note, lock)


def drop_hint(root, run_id):
    """The offer to delete runs/<id>/, but only while log.csv has no row for that run. A crash after we write the
    row and before git commits the results leaves the row in log.csv; deleting only the folder then would leave a
    row with no results, so we say to delete both, and only if --resume keeps failing."""
    both = f", or, if --resume keeps failing, delete runs/{run_id}/ and its row in log.csv"
    try:
        _, raw = read_log_raw(root)
    except P3Error:
        return both
    if any(cells and cells[0].strip() == run_id for _, cells in raw):
        return both
    return f", or delete runs/{run_id}/ to drop that run"


def new_run(root, cfg, split, limit, ids, workers, label, note, lock):
    if split not in SPLITS:
        raise P3Error(f"--split must be one of {', '.join(SPLITS)}")
    system, scorer = System(root, cfg), Scorer(root, cfg)
    check_log_header(root)
    changes = frozen_changes(root, cfg)
    if changes:
        lines = [f"data/{s}.jsonl {reason}; to restore it, run: {restore_command(root, s)}"
                 for s, reason in changes.items()]
        raise P3Error("we won't run while a frozen test set differs from the file you froze:\n  " +
                      "\n  ".join(lines) + "\nIf you must change it, run `python -m p3 freeze --force` and tell us why.")
    label = label if label is not None else cfg["label"]
    pending = pending_runs(root)
    finishing = [rid for rid, m in pending if m.get("status") == "done"]
    if finishing:
        rid = finishing[0]
        raise P3Error(f"run {rid} finished its cases, but its log row and results aren't committed yet. "
                      f"Run `python -m p3 run --resume {rid}` first" + drop_hint(root, rid) + ".")
    for rid, _ in pending:
        warn(f"run {rid} didn't finish; we leave it out of this commit. Finish it with "
             f"`python -m p3 run --resume {rid}`" + drop_hint(root, rid) + ".")
    exclude = [f"runs/{rid}" for rid, _ in pending]
    commit = gitops.commit_all(root, f"p3 run --split {split}: {label}", exclude=exclude)
    dirty = gitops.dirty_paths(root, gitops.pathspec(exclude=["runs"]))
    if dirty:
        raise P3Error("these files changed while we committed your code, so the run wouldn't belong to one "
                      "commit: " + ", ".join(dirty[:10]))
    all_cases = require_cases(root, split)
    chosen = select_cases(all_cases, limit, ids)
    partial = limit is not None or bool(ids) or len(chosen) < len(all_cases)
    if split != "dev":
        say(f"note: this is a {split} run. We log it like any run. Use your test sets only for the "
            f"comparison of versions.")
    run_id, started = new_run_id(root, split)
    run_dir = Path(root) / "runs" / run_id
    meta = {
        "run_id": run_id, "commit": commit, "data_sha256": data_hashes(root, cfg["score"]),
        "model": model_column(cfg["models"]), "models": cfg["models"], "started_utc": utc_text(started),
        "finished_utc": None,
        "p3_version": __version__, "partial": partial,
        "split": split, "version": label, "note": note, "cases": len(chosen),
        "case_ids": [c["id"] for c in chosen] if partial else None,
        "status": "running", "workers": workers or cfg["workers"],
        "python": platform.python_version(), "platform": platform.system(),
    }
    run_dir.mkdir(parents=True)
    write_json(run_dir / "meta.json", meta)
    say(f"run {run_id}: {len(chosen)} {split} cases at commit {commit[:12]}")
    try:
        system.setup()
    except Exception as e:
        shutil.rmtree(run_dir, ignore_errors=True)
        raise P3Error(f"setup() failed, so we stopped before the first case: {short_error(e)}") from None
    results, by_id, seconds = execute(system, scorer, chosen, {}, run_dir, meta["workers"], meta, lock)
    return finish(root, run_dir, meta, chosen, results, by_id, seconds)


def resume_run(root, cfg, resume, workers, lock):
    meta = find_unfinished(root, resume)
    run_id = meta["run_id"]
    run_dir = Path(root) / "runs" / run_id
    if meta.get("status") == "done":
        say(f"run {run_id}: all cases are done; adding the log row and committing the results")
        return log_and_commit(root, run_dir, meta)
    split = meta.get("split")
    if split not in SPLITS:
        raise P3Error(f"runs/{run_id}/meta.json has no valid split")
    dirty = gitops.dirty_paths(root, gitops.pathspec(exclude=["runs"]))
    if gitops.head(root) != meta.get("commit") or dirty:
        raise P3Error(f"your files changed since run {run_id} started, so the results wouldn't belong to one "
                      f"commit. Start a new run instead.")
    all_cases = require_cases(root, split)
    if data_hashes(root, cfg["score"]).get(f"data/{split}.jsonl") != (meta.get("data_sha256") or {}).get(
            f"data/{split}.jsonl"):
        raise P3Error(f"data/{split}.jsonl changed since run {run_id} started. Start a new run instead.")
    chosen = select_cases(all_cases, None, meta.get("case_ids")) if meta.get("case_ids") else all_cases
    system, scorer = System(root, cfg), Scorer(root, cfg)
    check_log_header(root)
    done = {i: line for i, line in read_predictions(run_dir / "predictions.jsonl").items()
            if i in {c["id"] for c in chosen}}
    say(f"run {run_id}: {len(chosen)} {split} cases at commit {meta['commit'][:12]}, {len(done)} done before, "
        f"{len(chosen) - len(done)} to go")
    try:
        system.setup()
    except Exception as e:
        raise P3Error(f"setup() failed: {short_error(e)}") from None
    results, by_id, seconds = execute(system, scorer, chosen, done, run_dir, workers or meta.get("workers") or
                                      cfg["workers"], meta, lock)
    return finish(root, run_dir, meta, chosen, results, by_id, seconds)


def execute(system, scorer, chosen, done, run_dir, n_workers, meta, lock):
    """Run predict and score on the cases that aren't done. Each finished case is saved at once."""
    t_start = time.monotonic()
    results, by_id = dict(done), {}
    by_case = {c["id"]: c for c in chosen}
    for cid, line in done.items():  # cases saved by an earlier attempt: score them again, without predict
        by_id[cid] = score_saved(scorer, by_case[cid], line)
    todo = [c for c in chosen if c["id"] not in done]
    progress = Progress(len(chosen), len(done))
    write_lock = threading.Lock()
    out = open(run_dir / "predictions.jsonl", "a", encoding="utf-8", newline="\n")

    stop = threading.Event()

    def task(c):
        if stop.is_set():  # after an interrupt or an error, the cases still waiting don't run
            return
        try:
            line, s = one_case(system, scorer, c)
        except BaseException:
            stop.set()
            raise
        try:
            text = json_dumps(line)
        except ValueError:
            line = {"id": c["id"], "output": None, "cost_usd": line.get("cost_usd", 0.0),
                    "providers": line.get("providers", []), "error": "unsaveable"}
            text, s = json_dumps(line), {"score": 0.0, "correct": False, "error": "predict failed"}
        with write_lock:  # save each case as soon as it is done, so a crash loses at most the cases in progress
            out.write(text + "\n")
            out.flush()
            results[line["id"]] = line
            by_id[line["id"]] = s
            progress.step(s["score"], line["cost_usd"])

    pool = ThreadPoolExecutor(max_workers=max(1, n_workers))
    try:
        pending = {pool.submit(task, c) for c in todo}
        while pending:  # a short wait, so Ctrl-C works on Windows too
            finished, pending = wait(pending, timeout=0.5, return_when=FIRST_COMPLETED)
            for f in finished:
                f.result()
    except BaseException as e:
        stop.set()
        pool.shutdown(wait=False, cancel_futures=True)  # no further cases, so no further cost
        with write_lock:
            out.close()
            meta["status"] = "interrupted"
            write_json(run_dir / "meta.json", meta)
        if isinstance(e, KeyboardInterrupt):
            say(f"\nstopped. To finish this run later, run: python -m p3 run --resume {meta['run_id']}")
            lock.release()
            os._exit(130)
        raise
    pool.shutdown()
    out.close()
    return results, by_id, time.monotonic() - t_start


def finish(root, run_dir, meta, chosen, results, by_id, seconds):
    order = [c["id"] for c in chosen]
    atomic_write_bytes(run_dir / "predictions.jsonl",
                       "".join(json_dumps(results[cid]) + "\n" for cid in order).encode("utf-8"))
    scores = [by_id[cid]["score"] for cid in order]
    cost = sum(results[cid]["cost_usd"] for cid in order)
    errors = [cid for cid in order if "error" in by_id[cid]]
    score_mean = sum(scores) / len(scores)
    write_json(run_dir / "scores.json", {
        "score_mean": round(score_mean, 6), "cases": len(order),
        "by_id": {cid: by_id[cid] for cid in order},
        "correct": sum(1 for cid in order if by_id[cid]["correct"]), "errors": len(errors),
        "cost_usd": round(cost, 6),
    })
    meta.update({"finished_utc": utc_text(utc_now()), "status": "done", "errors": len(errors),
                 "seconds": round(seconds, 1)})
    write_json(run_dir / "meta.json", meta)
    correct = sum(1 for cid in order if by_id[cid]["correct"])
    say(f"\nrun {meta['run_id']} finished: {correct} of {len(order)} correct, mean score {score_mean:.3f}, "
        f"cost ${cost:.4f}, {meta['seconds']:.0f} s")
    if errors:
        e = errors[0]
        warn(f"{len(errors)} cases failed with an error and score 0, e.g. {e}: "
             f"{results[e].get('error') or by_id[e].get('error')}. "
             f"The messages are in runs/{meta['run_id']}/predictions.jsonl and scores.json.")
    lines = [results[cid] for cid in order]
    unlisted = unlisted_slugs(lines, meta.get("models"))
    if unlisted:
        warn(redact(f"your code called {', '.join(unlisted)} through OpenRouter, but p3.toml doesn't list "
             f"{'it' if len(unlisted) == 1 else 'them'} with via = \"openrouter\". Add a [[models]] section for each "
             f"model, with provider and quantization. Until you do, we report this run as a problem in "
             f"`python -m p3 check`."))
    if not meta["partial"]:
        prev = previous_full_run(root, meta["split"], meta["version"], meta["run_id"])
        if prev:
            d = different_scores(root, prev, by_id)
            if d:
                say(f"compared with run {prev} of the same version: {d[0]} of {d[1]} cases have a different "
                    f"score")
    return log_and_commit(root, run_dir, meta)


def log_row(meta, scores, lines=()):
    """The log.csv row of a run. `lines` are the lines of its predictions.jsonl, for the providers column."""
    return {"run_id": meta["run_id"], "date_utc": meta["started_utc"], "commit": meta["commit"],
            "version": meta["version"], "split": meta["split"], "cases": str(scores["cases"]),
            "partial": "yes" if meta["partial"] else "no", "score_mean": fmt_number(scores["score_mean"], 4),
            "cost_usd": fmt_number(scores["cost_usd"], 6), "model": meta["model"], "note": meta.get("note") or "",
            "providers": providers_cell(lines)}


def existing_row(root, row):
    """True if log.csv has a complete row for this run that matches it; raise if it has a row that doesn't."""
    _, raw = read_log_raw(root)
    for n, cells in raw:
        if cells and cells[0] == row["run_id"]:
            if len(cells) == len(LOG_HEADER_V1):  # a row written before the providers column
                cells = cells + [""]
            same = len(cells) == len(LOG_HEADER) and all(cells[i] == row[k] for i, k in enumerate(LOG_HEADER))
            if not same:
                raise P3Error(f"log.csv line {n} has a row for run {row['run_id']} that doesn't match the saved "
                              f"results in runs/{row['run_id']}/. Delete that line, then finish the run.")
            return True
    return False


def log_and_commit(root, run_dir, meta):
    """Add the log row (once) and commit the run folder with log.csv, all or nothing.

    We run the guards first, then add the row, then commit. If anything fails, we put log.csv back as it was and
    unstage both, so the next commit of your code can't take a row without its results. `--resume` tries again."""
    run_id = meta["run_id"]
    log = Path(root) / "log.csv"
    paths = [f"runs/{run_id}", "log.csv"]
    before = log.read_bytes() if log.is_file() else None
    head_before = gitops.head(root)
    try:
        scores = read_json(run_dir / "scores.json")
        lines, problems = read_jsonl(run_dir / "predictions.jsonl")
        if problems:
            raise P3Error("; ".join(problems))
        cleaned = [clean_line(line) for _, line in lines]
        lines = [line for line, _ in cleaned]
        if any(changed for _, changed in cleaned):  # before we write log.csv or run any guard
            warn(SAVED_INVALID.format(path=f"runs/{run_id}/predictions.jsonl"))
            atomic_write_bytes(run_dir / "predictions.jsonl",
                               "".join(json_dumps(line) + "\n" for line in lines).encode("utf-8"))
        row = log_row(meta, scores, lines)
        gitops.remove_temp_files(root)
        gitops.guard(root, gitops.pathspec(include=paths, root=root))
        if not existing_row(root, row):
            append_log(root, row)
        gitops.commit_paths(root, paths, f"p3: results of run {run_id}")
    except BaseException as e:
        if gitops.head(root) != head_before:  # the results commit landed; keep log.csv as committed
            raise
        try:
            if before is None:
                log.unlink(missing_ok=True)
            elif log.read_bytes() != before:
                atomic_write_bytes(log, before)
        except OSError as restore_error:
            warn(f"couldn't put log.csv back as it was ({restore_error}); delete the row for run {run_id}")
        if gitops.head(root):
            gitops.git(root, "reset", "-q", "--", *paths, check=False)
        if not isinstance(e, (P3Error, OSError, ValueError, KeyError, TypeError)):
            raise  # e.g. Ctrl-C: log.csv is back as it was, and --resume finishes the run
        raise P3Error(f"{e}\nAll cases of run {run_id} are saved, and log.csv is as it was. After you fix this, "
                      f"run `python -m p3 run --resume {run_id}` to add the log row and commit, without running the "
                      f"cases again.") from None
    say(f"saved runs/{run_id}/ and a row in log.csv, and committed them")
    return run_id


def previous_full_run(root, split, version, run_id):
    _, rows = read_log(root)
    for r in reversed(rows):
        if (r.get("split") == split and r.get("partial") == "no" and r.get("version") == version
                and r.get("run_id") != run_id):
            return r.get("run_id")
    return None


def different_scores(root, run_a, by_id_b):
    if not safe_run_id(run_a):
        return None
    try:
        a = read_json(Path(root) / "runs" / run_a / "scores.json").get("by_id", {})
        common = [i for i in by_id_b if i in a]
        return sum(1 for i in common if scores_differ(a[i]["score"], by_id_b[i]["score"])), len(common)
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return None


def score_saved(scorer, case, line):
    try:
        return scorer.score(case, line["output"])
    except Exception as e:
        return {"score": 0.0, "correct": False, "error": f"score failed: {short_error(e)}"}


class Progress:
    def __init__(self, total, done):
        self.total, self.done, self.score, self.cost, self.n = total, done, 0.0, 0.0, 0
        self.last = time.monotonic()
        self.tty = sys.stdout.isatty()

    def step(self, score, cost):
        self.done += 1
        self.n += 1
        self.score += score
        self.cost += cost
        now = time.monotonic()
        if self.tty or now - self.last > 10 or self.done == self.total:
            self.last = now
            text = (f"{self.done}/{self.total} cases, mean score so far {self.score / self.n:.3f}, "
                    f"cost ${self.cost:.4f}")
            print(("\r" + text) if self.tty else text, end="" if self.tty else "\n", flush=True)
            if self.tty and self.done == self.total:
                print()


# ---- p3 scorer-check --------------------------------------------------------------------------------------------

def scorer_check():
    root = require_root()
    cfg = load_config(root)
    load_dotenv(root)
    dev, problems = load_cases(root / "data" / "dev.jsonl")
    cases_by_id = {c["id"]: c for c in dev}
    examples, ex_problems = load_scorer_examples(root, cases_by_id)
    problems += ex_problems
    if problems:
        raise P3Error("fix these problems first:\n  " + "\n  ".join(problems))
    if not examples:
        raise P3Error("scorer_examples.jsonl has no examples yet. Add a right and an almost right output for at "
                      "least one development case.")
    scorer = Scorer(root, cfg)
    failed = 0
    for ex in examples:
        try:
            s = scorer.score(ex["case"], ex["output"])
        except Exception as e:
            say(f"FAIL line {ex['line']} ({ex['id']}): {short_error(e)}")
            failed += 1
            continue
        right = ex["expected_score"] >= 1 - SCORE_TOLERANCE
        problems = []
        if abs(s["score"] - ex["expected_score"]) > SCORE_TOLERANCE:
            problems.append(f"score {s['score']:g}, expected {ex['expected_score']:g}")
        if s["correct"] != right:
            problems.append(f"correct is {str(s['correct']).lower()}, expected {str(right).lower()}")
        if problems:
            failed += 1
            say(f"FAIL line {ex['line']} ({ex['id']}): " + "; ".join(problems))
        else:
            say(f"ok   line {ex['line']} ({ex['id']}): score {s['score']:g}, correct {str(s['correct']).lower()}")
    ids_right = {ex["id"] for ex in examples if ex["expected_score"] >= 1 - SCORE_TOLERANCE}
    ids_almost = {ex["id"] for ex in examples if ex["expected_score"] < 1 - SCORE_TOLERANCE}
    if not ids_right & ids_almost:
        warn("add a right output (expected_score 1) and an almost right output (below 1) for the same case")
    say(f"\n{len(examples) - failed} of {len(examples)} examples scored as expected")
    return 1 if failed else 0
