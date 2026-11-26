"""The data files: cases, the inputs manifest and the scorer examples."""
import re
from pathlib import Path

from .common import (CASE_KEYS, LABEL_CHECKED, MANIFEST_KEYS, SOURCES, P3Error, canonical, read_jsonl,
                     sha256_raw)

DATE = re.compile(r"^\d{4}-\d{2}-\d{2}")
HEX64 = re.compile(r"^[0-9a-fA-F]{64}$")
URL = re.compile(r"^https?://\S+$")


def is_under(path, folder):
    """True if `path`, with links resolved, is inside `folder`."""
    try:
        Path(path).resolve().relative_to(Path(folder).resolve())
        return True
    except (ValueError, OSError):
        return False


def load_cases(path):
    """(cases, problems) for data/dev.jsonl or data/test.jsonl. Each problem names the file and line."""
    path = Path(path)
    name = f"data/{path.name}"
    if not path.is_file():
        return [], [f"{name} is missing"]
    rows, problems = read_jsonl(path)
    cases, seen = [], {}
    for n, case in rows:
        where = f"{name} line {n}"
        if not isinstance(case, dict):
            problems.append(f"{where}: each line must be a JSON object")
            continue
        missing = [k for k in CASE_KEYS if k not in case]
        if missing:
            problems.append(f"{where}: missing {', '.join(missing)}")
            continue
        cid = case["id"]
        if not isinstance(cid, str) or not cid.strip():
            problems.append(f"{where}: id must be non-empty text, e.g. \"dev-001\"")
            continue
        if case["source"] not in SOURCES:
            problems.append(f"{where}: source is {case['source']!r}; use one of {', '.join(SOURCES)}")
        if case["label_checked"] not in LABEL_CHECKED:
            problems.append(f"{where}: label_checked is {case['label_checked']!r}; use one of "
                            f"{', '.join(LABEL_CHECKED)}")
        if cid in seen:
            problems.append(f"{where}: id {cid!r} is also on line {seen[cid]}")
            continue
        seen[cid] = n
        cases.append(case)
    return cases, problems


def overlap(a, b, name_a="dev", name_b="test"):
    """Problems for cases that are in both sets: the same id, or the same input."""
    problems = []
    a_ids = {c["id"] for c in a}
    for c in b:
        if c["id"] in a_ids:
            problems.append(f"id {c['id']!r} is in both data/{name_a}.jsonl and data/{name_b}.jsonl")
    a_inputs = {}
    for c in a:
        a_inputs.setdefault(canonical(c["input"]), c["id"])
    for c in b:
        other = a_inputs.get(canonical(c["input"]))
        if other is not None and other != c["id"]:
            problems.append(f"{name_b} case {c['id']!r} has the same input as {name_a} case {other!r}")
    return problems


def check_manifest(root):
    """(problems, notes) for data/manifest.jsonl and the files it lists.

    A listed file that is here must match its hash. A listed file that isn't here (a large file kept out of Git)
    is a note, not a problem. A file in data/inputs/ that the manifest doesn't list is a problem.
    """
    root = Path(root)
    path = root / "data" / "manifest.jsonl"
    if not path.is_file():
        return ["data/manifest.jsonl is missing"], []
    rows, problems = read_jsonl(path)
    notes, listed = [], set()
    for n, item in rows:
        where = f"data/manifest.jsonl line {n}"
        if not isinstance(item, dict):
            problems.append(f"{where}: each line must be a JSON object")
            continue
        missing = [k for k in MANIFEST_KEYS if k not in item]
        if missing:
            problems.append(f"{where}: missing {', '.join(missing)}")
            continue
        rel = str(item["path"]).replace("\\", "/")
        f = root / rel
        if rel.startswith("/") or ".." in rel.split("/") or not rel.startswith("data/inputs/") or \
                not is_under(f, root / "data" / "inputs"):
            problems.append(f"{where}: path must be a file in data/inputs/, e.g. data/inputs/docs.zip")
            continue
        if not isinstance(item["sha256"], str) or not HEX64.match(item["sha256"]):
            problems.append(f"{where}: sha256 must be 64 hex characters")
            continue
        if not DATE.match(str(item["date"])):
            problems.append(f"{where}: date must start with YYYY-MM-DD")
        listed.add(rel)
        if not f.is_file():
            if URL.match(str(item["origin"])):
                notes.append(f"{rel} isn't here; it is listed in the manifest with origin {item['origin']}")
            else:
                problems.append(f"{rel} isn't here, so its origin must be a URL where we can download it")
        elif sha256_raw(f) != item["sha256"].lower():
            problems.append(f"{rel} doesn't match its sha256 in data/manifest.jsonl; it changed after you saved it")
    inputs = root / "data" / "inputs"
    if inputs.is_dir():
        for f in sorted(inputs.rglob("*")):
            rel = f.relative_to(root).as_posix()
            if f.is_file() and f.name != ".gitkeep" and rel not in listed and not f.name.startswith("."):
                problems.append(f"{rel} is in data/inputs/ but not in data/manifest.jsonl")
    return problems, notes


def load_scorer_examples(root, cases_by_id):
    """(examples, problems) for scorer_examples.jsonl.

    One line per output: {"id": <the id of a case in data/dev.jsonl>, "output": <the output>,
    "expected_score": 0..1}. An expected score of 1 marks a right output; below 1, an almost right one.
    """
    path = Path(root) / "scorer_examples.jsonl"
    if not path.is_file():
        return [], ["scorer_examples.jsonl is missing"]
    rows, problems = read_jsonl(path)
    examples = []
    for n, ex in rows:
        where = f"scorer_examples.jsonl line {n}"
        if not isinstance(ex, dict):
            problems.append(f"{where}: each line must be a JSON object")
            continue
        missing = [k for k in ("id", "output", "expected_score") if k not in ex]
        if missing:
            problems.append(f"{where}: missing {', '.join(missing)}")
            continue
        if not isinstance(ex["id"], str) or ex["id"] not in cases_by_id:
            problems.append(f"{where}: id {ex['id']!r} isn't a case in data/dev.jsonl")
            continue
        es = ex["expected_score"]
        if isinstance(es, bool) or not isinstance(es, (int, float)) or not 0 <= es <= 1:
            problems.append(f"{where}: expected_score must be a number from 0 to 1")
            continue
        examples.append({"line": n, "id": ex["id"], "case": cases_by_id[ex["id"]], "output": ex["output"],
                         "expected_score": float(es)})
    return examples, problems


def unchecked_test_labels(cases, split):
    """Problems for test cases whose correct answer nobody has read yet."""
    bad = [c["id"] for c in cases if c.get("label_checked") == "no"]
    if not bad:
        return []
    shown = ", ".join(bad[:10]) + (f" and {len(bad) - 10} more" if len(bad) > 10 else "")
    return [f"data/{split}.jsonl: {len(bad)} cases have label_checked \"no\" ({shown}). Read each correct "
            f"answer and set ok or fixed, or drop the case."]


def require_cases(root, split):
    cases, problems = load_cases(Path(root) / "data" / f"{split}.jsonl")
    if problems:
        raise P3Error("fix these problems in your cases first:\n  " + "\n  ".join(problems))
    if not cases:
        raise P3Error(f"data/{split}.jsonl has no cases yet")
    return cases
