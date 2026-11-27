"""`p3 freeze`, `p3 check` and `p3 doctor`.

`p3 check` never runs the team's code. It reads files and git history only, so it also works on a submission that
we unpack, and on runs and log rows written by hand. It reports problems in files instead of crashing on them.
"""
import math
import os
import platform
import re
import shutil
import sys
from pathlib import Path

from . import gitops
from .cases import (check_manifest, is_under, load_cases, load_scorer_examples, overlap,
                    unchecked_test_labels)
from .common import (DEFAULTS, FROZEN_SPLITS, LOG_HEADER, LOG_HEADER_V1, LOG_HEADERS, SPLITS, Lock, P3Error,
                     find_root, load_config, load_dotenv, name_problem, providers_cell, read_json, read_jsonl, redact,
                     require_root, say, scores_differ, set_config_values, sha256_file, unlisted_slugs, utc_now,
                     utc_text)
from .runner import extra_header_lines, read_log_raw, safe_run_id

RUN_ID = re.compile(r"^\d{8}-\d{6}-(dev|test|test2)$")
DATE_UTC = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
SHA40 = re.compile(r"^[0-9a-f]{40}$")
META_KEYS = ("run_id", "commit", "data_sha256", "model", "started_utc", "finished_utc", "p3_version", "partial")
REQUIRED_FILES = ("README.md", "pyproject.toml", ".env.example", ".gitignore", "data/dev.jsonl", "data/test.jsonl",
                  "data/manifest.jsonl", "score.py", "scorer_examples.jsonl", "log.csv", "failures.md")
TOLERANCE = 0.005


def is_number(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def load_all_cases(root):
    """{split: cases} for the splits that exist, and the problems in them, including overlaps."""
    root = Path(root)
    sets, problems = {}, []
    for split in SPLITS:
        path = root / "data" / f"{split}.jsonl"
        if split == "test2" and not path.is_file():
            continue
        cases, p = load_cases(path)
        sets[split] = cases
        problems += p
        if split == "test2" and not cases and not p:
            problems.append("data/test2.jsonl is empty; add cases or delete the file")
        if split in FROZEN_SPLITS:
            problems += unchecked_test_labels(cases, split)
    names = list(sets)
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            problems += overlap(sets[a], sets[b], a, b)
    return sets, problems


def frozen_hash(cfg, split):
    return (cfg or {}).get(f"frozen_{split}_sha256") or ""


# ---- p3 freeze --------------------------------------------------------------------------------------------------

def freeze(force=False):
    root = require_root()
    cfg = load_config(root)
    gitops.require_top(root)
    with Lock(root, "freeze"):
        load_dotenv(root)  # so the guard knows your keys, and refuses a case that holds one
        return _freeze(root, cfg, force)


def _freeze(root, cfg, force):
    from .runner import restore_command
    new_values, history, changed = {}, list(cfg["freeze_history"]), []
    now = utc_text(utc_now())
    for split in FROZEN_SPLITS:
        old = frozen_hash(cfg, split)
        if not old or (root / "data" / f"{split}.jsonl").is_file():
            continue
        if split == "test2" and force:  # the team drops its second test set
            new_values["frozen_test2_sha256"] = ""
            history.append(f"{now} test2 {old} removed (freeze --force)")
            changed.append(split)
            continue
        extra = " To drop your second test set, run `python -m p3 freeze --force`." if split == "test2" else ""
        raise P3Error(f"data/{split}.jsonl is missing, but you froze it. Put back the file you uploaded to "
                      f"Gradescope, e.g. with: {restore_command(root, split)}.{extra}")
    sets, problems = load_all_cases(root)
    if not sets.get("test") and not any("data/test.jsonl" in p for p in problems):
        problems.append("data/test.jsonl has no cases yet")
    if problems:
        raise P3Error("fix these problems before you freeze your test sets:\n  " + "\n  ".join(problems))
    # decide everything before we write anything
    for split in FROZEN_SPLITS:
        if split not in sets:
            continue
        h = sha256_file(root / "data" / f"{split}.jsonl")
        old = frozen_hash(cfg, split)
        if old and old != h and not force:
            raise P3Error(f"data/{split}.jsonl changed after you froze it.\n  frozen:  {old}\n  now:     {h}\n"
                          f"To get the frozen file back, run: {restore_command(root, split)}. To freeze the "
                          f"changed file anyway, run `python -m p3 freeze --force`, and tell us why.")
        if old != h:
            new_values[f"frozen_{split}_sha256"] = h
            changed.append(split)
            if old:
                history.append(f"{now} {split} {old} replaced by {h} (freeze --force)")
    if history != cfg["freeze_history"]:
        new_values["freeze_history"] = history
    for split, cases in sets.items():
        src = {s: sum(1 for c in cases if c["source"] == s) for s in ("public", "own", "generated")}
        chk = {s: sum(1 for c in cases if c["label_checked"] == s) for s in ("no", "ok", "fixed")}
        say(f"data/{split}.jsonl: {len(cases)} cases; source: {src['public']} public, {src['own']} own, "
            f"{src['generated']} generated; label_checked: {chk['no']} no, {chk['ok']} ok, {chk['fixed']} fixed")
    say("no case is in two sets, by id or by input")
    for split in FROZEN_SPLITS:
        if split in sets:
            say(f"sha256 of data/{split}.jsonl: {sha256_file(root / 'data' / f'{split}.jsonl')}")
    data_paths = [f"data/{s}.jsonl" for s in FROZEN_SPLITS
                  if s in sets or gitops.split_z(gitops.git(root, "ls-files", "-z", f"data/{s}.jsonl").stdout)]
    gitops.check_contents(root, [p for p in data_paths if (root / p).is_file()])  # before we write anything
    if new_values:
        set_config_values(root, new_values)
    paths = ["p3.toml"] + data_paths
    if new_values or gitops.dirty_paths(root, paths):  # also finishes a freeze whose commit failed before
        gitops.commit_paths(root, paths, "p3 freeze: " + ", ".join(p for p in paths if p != "p3.toml"))
        say("saved the hashes in p3.toml and committed them with the test sets")
    say("Upload data/test.jsonl to Gradescope, and don't edit it from now on.")
    return 0


# ---- p3 check ---------------------------------------------------------------------------------------------------

class Report:
    def __init__(self):
        self.problems, self.notes = [], []

    def problem(self, msg):
        self.problems.append(msg)

    def note(self, msg):
        self.notes.append(msg)


def as_float(text):
    try:
        x = float(text)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def check_runs(root, rep, reachable, cfg=None):
    """Check log.csv and the run folders. Returns {run_id: row} for the rows we could read."""
    root = Path(root)
    if not (root / "log.csv").is_file():
        return {}
    try:
        header, raw = read_log_raw(root)
    except P3Error as e:
        rep.problem(str(e))
        return {}
    if header not in LOG_HEADERS:
        rep.problem("the first line of log.csv must be exactly: " + ",".join(LOG_HEADER))
        return {}
    extra = extra_header_lines(root)
    if extra:
        rep.note(f"log.csv has the header line again on line {', '.join(map(str, extra))}, e.g. after a git merge. "
                 f"We skip it, and we remove it the next time you use `python -m p3 run`.")
    seen, logged = set(), {}
    for n, cells in raw:
        where = f"log.csv line {n}"
        if len(cells) == len(LOG_HEADER_V1):  # a row from before the providers column
            cells = cells + [""]
        if len(cells) != len(LOG_HEADER) or (header == LOG_HEADER_V1 and cells[-1]):
            rep.problem(f"{where}: {len(cells)} values instead of {len(header)}; put a value with a comma in "
                        f"double quotes")
            continue
        row = dict(zip(LOG_HEADER, cells))
        rid = row["run_id"].strip()
        if not rid:
            rep.problem(f"{where}: run_id is empty")
            continue
        if not safe_run_id(rid):
            rep.problem(f"{where}: run_id {rid!r} may use only letters, digits, '-', '_' and '.'")
            continue
        if rid in seen:
            rep.problem(f"{where}: run_id {rid} is on an earlier line too")
            continue
        seen.add(rid)
        logged[rid] = row
        if not RUN_ID.match(rid):
            rep.note(f"{where}: run_id {rid} isn't in the form YYYYMMDD-HHMMSS-<split>")
        if not DATE_UTC.match(row["date_utc"]):
            rep.problem(f"{where}: date_utc must look like 2026-12-02T10:15:00Z")
        commit = row["commit"].strip()
        if not SHA40.match(commit):
            rep.problem(f"{where}: commit must be the full 40-character hash from `git rev-parse HEAD`")
        elif reachable is not None and commit not in reachable:
            if gitops.commit_exists(root, commit):
                rep.problem(f"{where}: commit {commit[:12]} isn't on any branch. Did you rebase or amend after the "
                            f"run?")
            else:
                rep.problem(f"{where}: commit {commit[:12]} isn't in your git history")
        if row["split"] not in SPLITS:
            rep.problem(f"{where}: split must be one of {', '.join(SPLITS)}")
        if not row["cases"].strip().isdigit():
            rep.problem(f"{where}: cases must be a whole number")
        if row["partial"] not in ("yes", "no"):
            rep.problem(f"{where}: partial must be yes or no")
        sm, cost = as_float(row["score_mean"]), as_float(row["cost_usd"])
        if sm is None or not 0 <= sm <= 1:
            rep.problem(f"{where}: score_mean must be a number from 0 to 1")
        if cost is None or cost < 0:
            rep.problem(f"{where}: cost_usd must be a number, 0 or more")
        if not row["version"].strip():
            rep.problem(f"{where}: version is empty")
        check_run_folder(root, rep, where, rid, row, sm, cost, cfg)
    runs = root / "runs"
    if runs.is_dir():
        for d in sorted(runs.iterdir()):
            if d.is_dir() and d.name not in logged:
                status = ""
                try:
                    meta = read_json(d / "meta.json")
                    status = meta.get("status", "") if isinstance(meta, dict) else ""
                except (OSError, ValueError):
                    pass
                extra = " (it didn't finish; finish it with `python -m p3 run --resume`)" if status in (
                    "running", "interrupted", "done") else ""
                rep.note(f"runs/{d.name}/ has no row in log.csv{extra}")
    return logged


def check_run_folder(root, rep, where, rid, row, sm, cost, cfg=None):
    runs = Path(root) / "runs"
    d = runs / rid
    if not d.is_dir():
        rep.problem(f"{where}: runs/{rid}/ is missing")
        return
    if not is_under(d, runs):
        rep.problem(f"runs/{rid}/ is a link to a folder outside runs/")
        return
    missing = [f for f in ("meta.json", "predictions.jsonl", "scores.json") if not (d / f).is_file()]
    if missing:
        rep.problem(f"runs/{rid}/ is missing {', '.join(missing)}")
        return
    try:
        meta = read_json(d / "meta.json")
        scores = read_json(d / "scores.json")
    except (OSError, ValueError) as e:
        rep.problem(f"runs/{rid}/: {e}")
        return
    if not isinstance(meta, dict) or not isinstance(scores, dict):
        rep.problem(f"runs/{rid}/: meta.json and scores.json must each hold one JSON object")
        return
    m_missing = [k for k in META_KEYS if k not in meta]
    if m_missing:
        rep.problem(f"runs/{rid}/meta.json: missing {', '.join(m_missing)}")
    if "run_id" in meta and meta["run_id"] != rid:
        rep.problem(f"runs/{rid}/meta.json: run_id is {meta['run_id']!r}, not the folder name {rid!r}")
    if "commit" in meta and meta["commit"] != row["commit"].strip():
        rep.problem(f"runs/{rid}/meta.json: commit differs from the commit in log.csv")
    if "partial" in meta:
        if not isinstance(meta["partial"], bool):
            rep.problem(f"runs/{rid}/meta.json: partial must be true or false")
        elif row["partial"] in ("yes", "no") and meta["partial"] != (row["partial"] == "yes"):
            rep.problem(f"runs/{rid}/meta.json: partial differs from log.csv")
    ds = meta.get("data_sha256")
    if "data_sha256" in meta and not (isinstance(ds, dict) and all(
            isinstance(v, str) and re.fullmatch(r"[0-9a-fA-F]{64}", v) for v in ds.values())):
        rep.problem(f"runs/{rid}/meta.json: data_sha256 must map file paths to sha256 hashes")
    if meta.get("status") in ("running", "interrupted"):
        rep.problem(f"runs/{rid}/ didn't finish, but it has a row in log.csv")
    s_missing = [k for k in ("score_mean", "cases", "by_id") if k not in scores]
    if s_missing:
        rep.problem(f"runs/{rid}/scores.json: missing {', '.join(s_missing)}")
        return
    by_id = scores["by_id"] if isinstance(scores["by_id"], dict) else None
    if by_id is None:
        rep.problem(f"runs/{rid}/scores.json: by_id must be an object with one entry per case id")
        by_id = {}
    rows, p = read_jsonl(d / "predictions.jsonl")
    for msg in p:
        rep.problem(msg)
    pred_ids, pred_cost, bad, dupes, bad_cost = [], 0.0, 0, set(), []
    for _, line in rows:
        if not isinstance(line, dict) or any(k not in line for k in ("id", "output", "cost_usd")) or \
                not isinstance(line["id"], str):
            bad += 1
            continue
        if line["id"] in pred_ids:
            dupes.add(line["id"])
        pred_ids.append(line["id"])
        if is_number(line["cost_usd"]) and line["cost_usd"] >= 0:
            pred_cost += line["cost_usd"]
        else:
            bad_cost.append(line["id"])
    if bad:
        rep.problem(f"runs/{rid}/predictions.jsonl: {bad} lines lack a text id, output or cost_usd")
    if bad_cost:
        rep.problem(f"runs/{rid}/predictions.jsonl: cost_usd must be a number, 0 or more, for "
                    f"{', '.join(map(str, bad_cost[:10]))}")
    if dupes:
        rep.problem(f"runs/{rid}/predictions.jsonl: these ids are on more than one line: {', '.join(sorted(dupes))}")
    n_row = int(row["cases"]) if row["cases"].strip().isdigit() else None
    if n_row is not None:
        if scores["cases"] != n_row:
            rep.problem(f"runs/{rid}/scores.json: cases is {scores['cases']!r}, but log.csv says {n_row}")
        if len(pred_ids) != n_row:
            rep.problem(f"runs/{rid}/predictions.jsonl has {len(pred_ids)} lines, but log.csv says {n_row} cases")
    if set(pred_ids) != set(by_id):
        rep.problem(f"runs/{rid}/: the ids in predictions.jsonl and in scores.json by_id differ")
    per_case = []
    for cid, s in by_id.items():
        if not (isinstance(s, dict) and isinstance(s.get("correct"), bool) and is_number(s.get("score"))
                and 0 <= s["score"] <= 1):
            rep.problem(f"runs/{rid}/scores.json: by_id[{cid!r}] must be {{\"score\": 0..1, \"correct\": true/false}}")
            per_case = None
            break
        per_case.append(s["score"])
    sm_file = scores["score_mean"] if is_number(scores["score_mean"]) else None
    if sm_file is None:
        rep.problem(f"runs/{rid}/scores.json: score_mean must be a number")
    if sm is not None and sm_file is not None and abs(sm_file - sm) > TOLERANCE:
        rep.problem(f"{where}: score_mean {sm:g} differs from runs/{rid}/scores.json ({sm_file:g})")
    if per_case and sm_file is not None and abs(sum(per_case) / len(per_case) - sm_file) > TOLERANCE:
        rep.problem(f"runs/{rid}/scores.json: score_mean {sm_file:g} isn't the mean of the scores in by_id "
                    f"({sum(per_case) / len(per_case):.4f})")
    if cost is not None and abs(pred_cost - cost) > max(TOLERANCE, 0.01 * pred_cost):
        rep.problem(f"{where}: cost_usd {cost:g} differs from the sum in runs/{rid}/predictions.jsonl "
                    f"({pred_cost:.4f})")
    check_providers(rep, where, rid, row, rows, meta, cfg)


def provider_line_problem(line):
    """Why the providers value of one line of predictions.jsonl is wrong, or None. It never repeats a value."""
    calls = line.get("providers")
    if not isinstance(calls, list) or not all(isinstance(c, dict) for c in calls):
        return 'providers must be a list of {"slug", "provider"}'
    for n, c in enumerate(calls, 1):
        for k in ("slug", "provider"):
            problem = "is missing" if k not in c else name_problem(c[k])
            if problem:
                return f"providers entry {n}: {k} {problem}"
    return None


def check_providers(rep, where, rid, row, rows, meta, cfg):
    """The providers column against predictions.jsonl, and the OpenRouter models against p3.toml."""
    bad = []
    for n, line in rows:
        problem = provider_line_problem(line) if isinstance(line, dict) and "providers" in line else None
        if problem:
            rep.problem(f"runs/{rid}/predictions.jsonl line {n}: {problem}")
            bad.append(n)
    lines = [line for n, line in rows if n not in bad]
    expected = providers_cell(lines)
    if not bad and row["providers"] != expected:
        rep.problem(redact(f"{where}: providers is {row['providers']!r}, but runs/{rid}/predictions.jsonl has "
                           f"{expected!r}"))
    models = [m for src in (meta.get("models"), (cfg or {}).get("models")) if isinstance(src, list) for m in src]
    unlisted = unlisted_slugs(lines, models)
    if unlisted and cfg is not None:
        rep.problem(redact(f"runs/{rid}/: your code called {', '.join(unlisted)} through OpenRouter, but p3.toml "
                           f"doesn't list {'it' if len(unlisted) == 1 else 'them'} with via = \"openrouter\". Add a "
                           f"[[models]] section for each model, with provider and quantization."))


FAIL_GROUP = re.compile(r"^##\s+(.*?)\s*\((\d+)\s+cases?\)\s*$")
FAIL_RUNS = re.compile(r"^Runs:\s*(.*)$")
FAIL_DIFF = re.compile(r"^Cases with a different score in the two runs:\s*(\d+)\s+of\s+(\d+)\s*$")


def check_failures(root, rep, logged):
    path = Path(root) / "failures.md"
    if not path.is_file():
        return
    text = re.sub(r"<!--.*?-->", "", path.read_bytes().decode("utf-8-sig", errors="replace"), flags=re.S)
    runs, diff, groups, current = None, None, [], None
    for line in text.split("\n"):
        s = line.strip()
        m = FAIL_RUNS.match(s)
        if m:
            runs = [r.strip() for r in m.group(1).split(",") if r.strip()]
            continue
        m = FAIL_DIFF.match(s)
        if m:
            diff = (int(m.group(1)), int(m.group(2)))
            continue
        m = FAIL_GROUP.match(s)
        if m:
            current = {"name": m.group(1), "count": int(m.group(2)), "ids": []}
            groups.append(current)
            continue
        if s.startswith("#"):
            current = None
            continue
        if current is not None and s:
            current["ids"] += [i.strip() for i in s.split(",") if i.strip() and i.strip() != "..."]
    if not groups:
        rep.note("failures.md has no failure groups yet (headings like \"## <what went wrong> (14 cases)\")")
        return
    runs_ok = False
    if runs is None:
        rep.problem("failures.md: add a line \"Runs: <run id>, <run id>\" with the two runs you read")
    elif len(runs) != 2 or len(set(runs)) != 2:
        rep.problem(f"failures.md: the Runs: line must name exactly two different runs, not {len(runs)}")
    else:
        missing = [r for r in runs if r not in logged or not (Path(root) / "runs" / r / "scores.json").is_file()]
        for r in missing:
            rep.problem(f"failures.md: run {r} isn't in log.csv with its run folder")
        runs_ok = not missing
    if diff is None:
        rep.problem("failures.md: add a line \"Cases with a different score in the two runs: N of M\"")
    seen = {}
    for g in groups:
        if len(g["ids"]) != g["count"]:
            rep.problem(f"failures.md: group \"{g['name']}\" says {g['count']} cases but lists {len(g['ids'])} ids")
        for i in g["ids"]:
            if i in seen:
                rep.problem(f"failures.md: case {i} is in two groups (\"{seen[i]}\" and \"{g['name']}\")")
            seen[i] = g["name"]
    if runs_ok:
        by_ids = [run_scores(root, r) for r in runs]
        if all(b is not None for b in by_ids):
            a, b = by_ids
            common = [i for i in a if i in b]
            actual = (sum(1 for i in common if scores_differ(a[i]["score"], b[i]["score"])), len(common))
            if diff is not None and actual != diff:
                rep.note(f"failures.md says {diff[0]} of {diff[1]} cases have a different score in the two runs; "
                         f"we count {actual[0]} of {actual[1]} in their scores.json files")
            wrong = {i for x in (a, b) for i, s in x.items() if not s["correct"]}
            if wrong != set(seen):
                extra, missing = sorted(set(seen) - wrong), sorted(wrong - set(seen))
                parts = ([f"not in a group: {', '.join(missing)}"] if missing else []) + (
                    [f"correct in both runs: {', '.join(extra)}"] if extra else [])
                rep.note("failures.md: the grouped ids differ from the cases that were wrong in either run (" +
                         "; ".join(parts) + ")")


def run_scores(root, run_id):
    """by_id of a run, or None if we can't read it."""
    try:
        by_id = read_json(Path(root) / "runs" / run_id / "scores.json")["by_id"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if not isinstance(by_id, dict) or not all(isinstance(s, dict) and is_number(s.get("score")) and
                                              isinstance(s.get("correct"), bool) for s in by_id.values()):
        return None
    return by_id


def check(quiet=False, scan_history=True):
    root = find_root() or Path.cwd()
    rep = Report()
    cfg = None
    if (root / "p3.toml").is_file():
        try:
            cfg = load_config(root)
        except P3Error as e:
            rep.problem(str(e))
        if cfg and cfg["model"]:
            rep.note(old_model_line(cfg["model"]))
    else:
        rep.note("p3.toml is missing, so we can't compare your test sets with their frozen hashes")
    for f in REQUIRED_FILES:
        if not (root / f).is_file():
            rep.problem(f"{f} is missing")
    if not (cfg and cfg.get("command")) and not (root / (cfg or DEFAULTS)["predict"]).is_file():
        rep.problem(f"{(cfg or DEFAULTS)['predict']} is missing")
    for f in ("uv.lock", ".gitattributes"):
        if not (root / f).is_file():
            rep.note(f"{f} is missing")
    ga = root / ".gitattributes"
    if ga.is_file() and not re.search(r"^log\.csv\s.*merge=union", ga.read_text(encoding="utf-8"), re.M):
        rep.note(".gitattributes has no line \"log.csv merge=union\"")

    sets, problems = load_all_cases(root)
    for p in problems:
        rep.problem(p)
    for split in FROZEN_SPLITS:
        f = root / "data" / f"{split}.jsonl"
        frozen = frozen_hash(cfg, split)
        if not f.is_file():
            if frozen:
                rep.problem(f"data/{split}.jsonl is missing, but you froze it")
            continue
        if not frozen:
            rep.note(f"data/{split}.jsonl isn't frozen yet (run `python -m p3 freeze`)")
        elif sha256_file(f) != frozen:
            rep.problem(f"data/{split}.jsonl changed after you froze it")
    p, notes = check_manifest(root)
    for x in p:
        rep.problem(x)
    for x in notes:
        rep.note(x)
    if (root / "scorer_examples.jsonl").is_file():
        examples, p = load_scorer_examples(root, {c["id"]: c for c in sets.get("dev", [])})
        for x in p:
            rep.problem(x)
        es = {}
        for ex in examples:
            es.setdefault(ex["id"], set()).add(ex["expected_score"] >= 1 - 1e-6)
        if not any(v == {True, False} for v in es.values()):
            rep.note("scorer_examples.jsonl needs a right and an almost right output for the same case")

    for entry in (cfg or {}).get("freeze_history", []):
        parts = entry.split()
        if len(parts) >= 4 and parts[3] == "removed":
            rep.note(f"you removed data/{parts[1]}.jsonl on {parts[0][:10]} (freeze --force); its frozen hash was "
                     f"{parts[2][:12]}")
        elif len(parts) >= 3:
            rep.note(f"you froze data/{parts[1]}.jsonl again on {parts[0][:10]} (freeze --force); the earlier hash "
                     f"was {parts[2][:12]}")
    is_repo = False
    if not shutil.which("git"):
        rep.note("git isn't installed, so we can't check the commits in log.csv")
    elif not (root / ".git").exists():
        rep.note("this folder has no .git of its own (e.g. an unpacked submission), so we can't check the commits "
                 "in log.csv. Clone history.bundle to check them.")
    elif gitops.is_repo(root):
        top = gitops.toplevel(root)
        if not gitops.same_dir(top, root):
            rep.problem(f"p3 must be at the top of its own git repository; the repository starts at {top}")
        else:
            is_repo = True
    reachable = None
    if is_repo:
        load_dotenv(root)
        tracked = gitops.split_z(gitops.git(root, "ls-files", "-z").stdout)
        secrets = [x for x in tracked if gitops.is_secret_path(x)]
        if secrets:
            rep.problem("git tracks a file that may hold your API key: " + ", ".join(secrets))
        shas = list(gitops.pinned_refs(root).values())
        reachable = gitops.reachable_commits(root, shas)
        for path, commit, reason in gitops.history_problems(root, shas):
            if path not in secrets:
                rep.problem(f"{path} in commit {commit[:12]} of your git history {reason}; `python -m p3 pack` "
                            f"says how to remove it")
        exact, pattern = gitops.history_content(root, shas) if scan_history else ([], [])
        for path, commit in exact:
            rep.problem(f"{path} in commit {commit[:12]} of your git history holds one of your keys; "
                        f"`python -m p3 pack` says what to do")
        for path, commit in pattern:
            extra = "" if gitops.pattern_only_warns(path, pack=True) else (
                "; `python -m p3 pack` refuses it unless you confirm with --confirm-not-live-keys that it isn't a "
                "live key")
            rep.note(f"{path} in commit {commit[:12]} holds text that looks like an API key (sk-...){extra}")
    logged = check_runs(root, rep, reachable, cfg)
    check_failures(root, rep, logged)

    if not quiet:
        for p in rep.problems:
            say(f"problem: {p}")
        for n in rep.notes:
            say(f"note: {n}")
        say(f"\n{len(rep.problems)} problems, {len(rep.notes)} notes" +
            ("" if rep.problems else ". Your files are in the right format."))
    return rep


def old_model_line(slug):
    """The note for a p3.toml from before [[models]], with the line model = "..."."""
    return redact(f'p3.toml has the older line model = "{slug}". We count it as one model through the course app, '
                  f'so your runs work as before. To add a model through OpenRouter, replace that line with one '
                  f'[[models]] section per model at the end of p3.toml, e.g.\n'
                  f'      [[models]]\n      slug = "{slug}"\n      via = "course"')


# ---- p3 doctor --------------------------------------------------------------------------------------------------

def doctor():
    fails = 0

    def line(status, msg):
        nonlocal fails
        fails += status == "FAIL"
        say(f"{status:<4} {msg}")

    v = sys.version_info
    line("ok" if v >= (3, 10) else "FAIL", f"Python {platform.python_version()} ({sys.executable}); p3 needs 3.10 "
                                          f"or newer")
    line("ok", f"{platform.system()} {platform.release()}")
    root = find_root()
    if root is None:
        line("FAIL", "p3.toml isn't here; run p3 from the top folder of your repository")
        return 1
    line("ok", f"repository folder {root}")
    if shutil.which("git") is None:
        line("FAIL", "git isn't installed or isn't on your PATH")
    else:
        try:
            gitops.require_top(root)
            top_ok = True
        except P3Error as e:
            line("FAIL", str(e))
            top_ok = False
        if top_ok:
            line("ok", gitops.git(root, "--version").stdout.strip())
            if gitops.identity_args(root):
                line("note", f"git has no user.name or user.email; p3 commits as \"{gitops.FALLBACK_NAME}\". "
                             f"Set yours with `git config --global user.name \"Your Name\"` and user.email.")
            tracked = [x for x in gitops.split_z(gitops.git(root, "ls-files", "-z").stdout)
                       if gitops.is_secret_path(x)]
            if tracked:
                line("FAIL", f"git tracks {', '.join(tracked)}; run `git rm --cached <file>` and make a new key")
            elif gitops.git(root, "check-ignore", "-q", ".env", check=False).returncode != 0:
                line("FAIL", ".gitignore doesn't exclude .env")
            else:
                line("ok", ".env is excluded from git")
    try:
        cfg = load_config(root)
        line("ok", "p3.toml is readable")
    except P3Error as e:
        line("FAIL", str(e))
        return 1
    load_dotenv(root)
    from .runner import Scorer, System
    try:
        System(root, cfg)
        line("ok", f"command: {cfg['command']}" if cfg["command"] else f"{cfg['predict']} defines predict(case)")
    except P3Error as e:
        line("FAIL", str(e))
    try:
        Scorer(root, cfg)
        line("ok", f"{cfg['score']} defines score(case, output)")
    except P3Error as e:
        line("FAIL", str(e))
    line("ok" if os.environ.get("OPENAI_API_KEY") else "note",
         "OPENAI_API_KEY is " + ("set" if os.environ.get("OPENAI_API_KEY") else "not set (in .env or your shell)"))
    base = os.environ.get("OPENAI_BASE_URL")
    line("ok", f"OPENAI_BASE_URL is {base}" if base else "OPENAI_BASE_URL is not set, so OpenAI's own address is used")
    if any(m.get("via") == "openrouter" for m in cfg["models"]):
        line("ok" if os.environ.get("OPENROUTER_API_KEY") else "note",
             "OPENROUTER_API_KEY is " + ("set" if os.environ.get("OPENROUTER_API_KEY") else
                                         "not set (in .env or your shell)"))
    if cfg["model"]:
        line("note", old_model_line(cfg["model"]))
    elif cfg["models"]:
        for m in cfg["models"]:
            line("ok", redact(f"model {m['slug']}, " + (
                "through the course app" if m["via"] == "course" else
                f"through OpenRouter from {m['provider']} at {m['quantization']}")))
    else:
        line("note", "p3.toml lists no models. Add a [[models]] section for each model your system calls, so that "
                     "we record it in log.csv.")
    if cfg["workers"] > 1:
        line("note", f"workers = {cfg['workers']}: your predict and score functions must work in parallel threads")
    ga = root / ".gitattributes"
    if not (ga.is_file() and re.search(r"^log\.csv\s.*merge=union", ga.read_text(encoding="utf-8"), re.M)):
        line("note", "add the line \"log.csv merge=union\" to .gitattributes, so teammates' log rows merge")
    for f in ("pyproject.toml", "uv.lock"):
        if not (root / f).is_file():
            line("note", f"{f} is missing; we use `uv sync` to install your packages when we rerun your code")
    if shutil.which("uv") is None:
        line("note", "uv isn't installed; see https://docs.astral.sh/uv/ to install it")
    say("\n" + ("everything p3 needs is in place" if not fails else f"{fails} problems to fix"))
    return 1 if fails else 0
