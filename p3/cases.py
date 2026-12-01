"""Your cases in data/dev.jsonl, data/test.jsonl and data/test2.jsonl, and the examples in scorer_examples.jsonl.

Only four mistakes end a run: a case with no id, input or expected; an id used twice in one file; a line that isn't
valid JSON; and (in git) a key in a file we would commit. Everything else is a warning.
"""
import json
from pathlib import Path

from .common import (SCORER_EXAMPLES, SPLITS, P3Error, canonical, join_words, json_loads, lines_of, plural, say,
                     some_ids)

REQUIRED = ("id", "input", "expected")
SOURCES = {"public": "public", "own": "your own", "generated": "generated"}
CHECKED = ("ok", "fixed")


def read_case_file(root, split):
    """(cases, problems) for data/<split>.jsonl; cases is None if the file isn't there. Each case gets "_line"."""
    name = f"data/{split}.jsonl"
    path = Path(root) / name
    if not path.is_file():
        return None, []
    try:
        text = path.read_bytes().decode("utf-8-sig")
    except UnicodeDecodeError:
        return [], [f"Problem in {name}: we can't read the file as UTF-8 text. Save it as UTF-8, then run again."]
    cases, problems, first_line = [], [], {}
    for n, line in enumerate(lines_of(text), 1):
        if not line.strip():
            continue
        try:
            case = json_loads(line)
        except json.JSONDecodeError as e:
            problems.append(f"Problem in {name}, line {n}: we can't read this line as JSON ({e.msg} at column "
                            f"{e.colno}).")
            continue
        except ValueError as e:
            problems.append(f"Problem in {name}, line {n}: we can't read this line as JSON ({e}).")
            continue
        if not isinstance(case, dict):
            problems.append(f'Problem in {name}, line {n}: the line isn\'t a case. Write each case as one JSON object '
                            f'with "id", "input" and "expected", or delete the line.')
            continue
        missing = [k for k in REQUIRED if k not in case or (k == "id" and case[k] in (None, ""))]
        if missing:
            fields = " or ".join(f'"{k}"' for k in missing)
            problems.append(f"Problem in {name}, line {n}: the case has no {fields}. Add it, or delete the line.")
            continue
        cid = case["id"]
        if not isinstance(cid, (str, int)) or isinstance(cid, bool):
            problems.append(f'Problem in {name}, line {n}: the "id" must be text, e.g. "{split}-001".')
            continue
        if cid in first_line:
            problems.append(f"Problem: the id {cid} is used twice, in {name} lines {first_line[cid]} and {n}. Give "
                            f"each case its own id.")
            continue
        first_line[cid] = n
        cases.append(dict(case, _line=n))
    return cases, problems


def without_line(case):
    return {k: v for k, v in case.items() if k != "_line"}


def summary(name, cases):
    """The count line of one case file, and its warnings."""
    def source(c):
        v = c.get("source")
        return v if isinstance(v, str) or v is None else repr(v)

    counts = {key: sum(1 for c in cases if source(c) == key) for key in SOURCES}
    parts = [f"{counts[k]:,} {label}" for k, label in SOURCES.items() if counts[k]]
    no_source = [c["id"] for c in cases if source(c) is None]
    odd_source = [c["id"] for c in cases if source(c) is not None and source(c) not in SOURCES]
    line = f"{name}: {plural(len(cases), 'case')}" + (f", {join_words(parts)}" if parts else "")
    warnings = []
    if no_source:
        warnings.append(f'{plural(len(no_source), "case")} in {name} {"has" if len(no_source) == 1 else "have"} no '
                        f'"source": {some_ids(no_source, 3)}. Add "source": "public", "own" or "generated", so that '
                        f'we can count the cases your team wrote.')
    if odd_source:
        warnings.append(f'{plural(len(odd_source), "case")} in {name} {"has" if len(odd_source) == 1 else "have"} a '
                        f'source other than "public", "own" or "generated": {some_ids(odd_source, 3)}.')
    return line, warnings


def unchecked(split, cases):
    bad = [c for c in cases if not isinstance(c.get("label_checked"), str) or c["label_checked"] not in CHECKED]
    if not bad:
        return []
    why = "label_checked missing" if all("label_checked" not in c for c in bad) else \
        'label_checked isn\'t "ok" or "fixed"'
    what = plural(len(bad), "test answer") if split == "test" else \
        f"{plural(len(bad), 'answer')} in data/{split}.jsonl"
    return [f"you haven't checked {what} by hand yet ({why}): {some_ids([c['id'] for c in bad], 2)}."]


def overlaps(sets, most=5):
    """Warnings for cases that are in two of the sets, with the same id or the same input."""
    out = []
    names = list(sets)
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            ids_a = {c["id"] for c in sets[a]}
            inputs_a = {}
            for c in sets[a]:
                inputs_a.setdefault(canonical(c["input"]), c["id"])
            for c in sets[b]:
                if c["id"] in ids_a:
                    out.append(f"the id {c['id']} is in both data/{a}.jsonl and data/{b}.jsonl. Remove it from one "
                               f"of the two sets.")
                elif canonical(c["input"]) in inputs_a:
                    out.append(f"{c['id']} has the same input as {inputs_a[canonical(c['input'])]}. Remove it from "
                               f"one of the two sets.")
    if len(out) > most:
        out = out[:most] + [f"{len(out) - most:,} more cases are in two sets, with the same id or the same input."]
    return out


def read_all(root, split):
    """Read every case file, print the Cases section, and return the cases of `split`. Raises P3Error for the
    mistakes that end a run."""
    sets, problems = {}, []
    for s in SPLITS:
        cases, p = read_case_file(root, s)
        problems += p
        if cases is not None:
            sets[s] = cases
    if problems:
        shown = problems[:10]
        if len(problems) > 10:
            shown.append(f"... and {len(problems) - 10} more problems like these.")
        raise P3Error("\n".join(shown))
    if not sets.get(split):
        what = "is missing" if split not in sets else "has no cases yet"
        raise P3Error(f"Problem: data/{split}.jsonl {what}. Write your cases in it, one JSON object per line with "
                      f'"id", "input" and "expected", then run again.')
    say("Cases")
    warnings = []
    for s in SPLITS:
        if s not in sets:
            if s != "test2":
                warnings.append(f"data/{s}.jsonl is missing.")
            continue
        line, w = summary(f"data/{s}.jsonl", sets[s])
        say("  " + line)
        warnings += w
        if s != "dev":
            warnings += unchecked(s, sets[s])
    warnings += overlaps(sets)
    for w in warnings:
        say("  Warning: " + w)
    return [without_line(c) for c in sets[split]], {c["id"]: without_line(c) for c in sets.get("dev", [])}


def check_scorer_examples(root, dev_by_id, scorer):
    """Run score.py on each line of scorer_examples.jsonl and print the Scorer examples section. Only warnings.
    Returns the total cost_usd that score() returned for the examples."""
    say("Scorer examples")
    path = Path(root) / SCORER_EXAMPLES
    warnings, examples = [], []
    if path.is_file():
        for n, line in enumerate(lines_of(path.read_bytes().decode("utf-8-sig", errors="replace")), 1):
            if not line.strip():
                continue
            try:
                ex = json_loads(line)
            except ValueError:
                warnings.append(f"we can't read line {n} of {SCORER_EXAMPLES} as JSON.")
                continue
            if not isinstance(ex, dict) or any(k not in ex for k in ("id", "output", "expected_score")):
                warnings.append(f'line {n} of {SCORER_EXAMPLES} needs "id", "output" and "expected_score".')
                continue
            es = ex["expected_score"]
            if isinstance(es, bool) or not isinstance(es, (int, float)) or not 0 <= es <= 1:
                warnings.append(f"line {n} of {SCORER_EXAMPLES}: expected_score must be a number from 0 to 1.")
                continue
            if not isinstance(ex["id"], (str, int)) or ex["id"] not in dev_by_id:
                warnings.append(f"line {n} of {SCORER_EXAMPLES}: {ex['id']} isn't a case in data/dev.jsonl.")
                continue
            examples.append(ex)
    if not examples:
        warnings.append(f"{SCORER_EXAMPLES} has no examples yet. Add a right output and an almost right output for "
                        f"one dev case.")
    mismatches, cost = 0, 0.0
    for ex in examples:
        expected = ex["expected_score"]
        kind = "right output" if expected == 1 else "almost right output"
        try:
            got = scorer.score(dev_by_id[ex["id"]], ex["output"])
        except Exception as e:  # the team's code
            warnings.append(f"for {ex['id']}, score.py raised an error on the {kind}: {type(e).__name__}: {e}")
            mismatches += 1
            continue
        cost += got.get("cost_usd", 0.0)
        if got["score"] != expected:
            warnings.append(f"for {ex['id']}, you expected {expected:g} for the {kind}, but score.py gave "
                            f"{got['score']}.")
            mismatches += 1
        elif got["correct"] != (expected == 1):
            warnings.append(f"for {ex['id']}, score.py marked the {kind} as "
                            f"{'correct' if got['correct'] else 'not correct'}.")
            mismatches += 1
    if examples and not mismatches:
        say(f"  {plural(len(examples), 'example')}, and score.py gave the score you expected for each.")
    for w in warnings:
        say("  Warning: " + w)
    return cost
