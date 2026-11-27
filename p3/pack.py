"""`p3 pack` and `p3 init`."""
import json
import os
import re
import shutil
import tempfile
import zipfile
from pathlib import Path

from . import gitops
from . import __version__
from .common import MAX_FILE_BYTES, Lock, P3Error, load_dotenv, require_root, say, utc_now, utc_text, warn

BUNDLE = "history.bundle"
ZIP_NAME = "submission.zip"
TEMPLATES = Path(__file__).resolve().parent / "templates"
# Files whose names would act on the template folder itself, so we store them under other names.
RENAMED = {"gitignore": ".gitignore", "gitattributes": ".gitattributes", "env.example": ".env.example"}

PACK_INFO = "pack.json"
REWRITE_NOTE = ("Rewriting your git history would change the commits in log.csv, so ask the course staff before you "
                "do that.")
HISTORY_FIX = ("First, if a key is in there, revoke it at the provider (for OpenAI, at "
               "https://platform.openai.com/api-keys, and for OpenRouter, at https://openrouter.ai/keys) and make a "
               "new one; then the old key is useless to anyone. " + REWRITE_NOTE)


def has_link_ancestor(root, rel):
    """True if a folder on the way to `rel`, or `rel` itself, is a symbolic link."""
    p = Path(root)
    for part in Path(rel).parts:
        p = p / part
        if p.is_symlink():
            return True
    return False


def pack(confirm_not_live_keys=False):
    root = require_root()
    gitops.require_top(root)
    with Lock(root, "pack"):
        if gitops.head(root) is None:
            raise P3Error("your repository has no commits yet; commit your work first")
        load_dotenv(root)
        return _pack(root, confirm_not_live_keys)


def history_check(root, shas, confirm):
    """Raise if the history of `shas` has key files, large files or one of your keys, or text like an API key
    (sk-...) outside runs/ and data/inputs/ that you haven't confirmed (the cases and scorer examples count too).
    Returns the key-like hits, for pack.json."""
    hist = list(gitops.history_problems(root, shas))
    exact, pattern = gitops.history_content(root, shas)
    hist += [(path, commit, "holds one of your keys") for path, commit in exact]
    if hist:
        lines = [f"{path} in commit {commit[:12]} {reason}" for path, commit, reason in hist]
        raise P3Error("we won't put your git history in the zip, because it has:\n  " + "\n  ".join(lines) +
                      "\n" + HISTORY_FIX)
    outside = [(p, c) for p, c in pattern if not gitops.pattern_only_warns(p, pack=True)]
    for path, commit in pattern:
        gitops.warn_once(f"{path} in commit {commit[:12]} holds text that looks like an API key (sk-...).")
    if outside and not confirm:
        lines = [f"{path} in commit {commit[:12]}" for path, commit in outside]
        raise P3Error("your git history has text that looks like an API key (sk-...) in:\n  " + "\n  ".join(lines) +
                      "\nIf any of it is a real key, revoke it at the provider first. " + REWRITE_NOTE +
                      "\nIf none of it is a live key, run `python -m p3 pack --confirm-not-live-keys`; we record "
                      "that in pack.json in the zip.")
    return [{"source": "history", "path": p, "commit": c} for p, c in pattern]


def unreachable_logged_commits(root, shas):
    from .runner import read_log
    reachable = gitops.reachable_commits(root, shas)
    _, rows = read_log(root)
    full = re.compile(r"^[0-9a-f]{40}$", re.I)  # a short hash is a check problem of its own
    out = []
    for r in rows:
        commit = (r.get("commit") or "").strip()
        if r.get("run_id") and full.match(commit) and commit.lower() not in reachable:
            out.append((r["run_id"], commit))
    return out


def _pack(root, confirm):
    gitops.remove_temp_files(root)
    pinned = gitops.pinned_refs(root)  # resolved once: we scan and bundle exactly these commits
    shas = list(pinned.values())
    missing = unreachable_logged_commits(root, shas)
    if missing:
        lines = [f"run {rid}: commit {c[:12]}" for rid, c in missing]
        raise P3Error("these commits in log.csv aren't on any branch. Did you rebase or amend after the run?\n  " +
                      "\n  ".join(lines) + "\nAsk the course staff how to recover them before you hand in.")
    key_like = history_check(root, shas, confirm)
    from .checks import check
    rep = check(quiet=True, scan_history=False)
    if rep.problems:
        warn(f"`python -m p3 check` finds {len(rep.problems)} problems; run it to see them. We pack anyway.")
    if gitops.is_dirty(root):
        warn("you have changes that aren't committed. They are in the zip's files but not in history.bundle. "
             "Commit them and pack again.")

    files, skipped = [], []
    for rel in gitops.files_to_commit(root, gitops.pathspec()):
        f = root / rel
        if rel in (ZIP_NAME, BUNDLE, PACK_INFO) or gitops.is_secret_path(rel):
            continue
        if has_link_ancestor(root, rel):
            skipped.append((rel, "is or is inside a symbolic link"))
            continue
        if not f.is_file():
            continue
        if f.stat().st_size > MAX_FILE_BYTES:
            skipped.append((rel, f"is over {MAX_FILE_BYTES // 1_000_000} MB; list it in data/manifest.jsonl"))
            continue
        files.append(rel)
    key_like += [{"source": "working tree", "path": p}
                 for p in gitops.check_contents(root, files, confirm=confirm, pack=True)]

    out = root / ZIP_NAME
    with tempfile.TemporaryDirectory() as tmp:
        bundle = Path(tmp) / BUNDLE
        gitops.git(root, "bundle", "create", str(bundle), *pinned)
        gitops.git(root, "bundle", "verify", str(bundle))
        heads = {}
        for line in gitops.git(root, "bundle", "list-heads", str(bundle)).stdout.splitlines():
            sha, _, ref = line.partition(" ")
            heads[ref] = sha
        if heads != pinned:  # git bundles refs, not commits, so we confirm they still point where we scanned
            raise P3Error("a branch or tag changed while we packed. Run `python -m p3 pack` again.")
        fd, part = tempfile.mkstemp(dir=root, prefix=".submission-", suffix=".zip.part")  # created exclusively
        try:
            with os.fdopen(fd, "wb") as raw, zipfile.ZipFile(raw, "w", zipfile.ZIP_DEFLATED) as z:
                for rel in sorted(files):
                    z.write(root / rel, rel)
                z.write(bundle, BUNDLE)
                info = {"p3_version": __version__, "packed_utc": utc_text(utc_now()), "refs": pinned,
                        "confirm_not_live_keys": bool(confirm), "key_like_text": key_like}
                z.writestr(PACK_INFO, json.dumps(info, indent=2) + "\n")
            os.replace(part, out)
        except BaseException:
            Path(part).unlink(missing_ok=True)
            raise
    size = out.stat().st_size
    say(f"wrote {ZIP_NAME}: {len(files)} files and {BUNDLE}, {size / 1e6:.1f} MB")
    for rel, reason in skipped:
        say(f"left out {rel}, which {reason}")
    if size > 100e6:
        warn("the zip is over 100 MB, which Gradescope may refuse. Keep large inputs out of git.")
    say("Upload submission.zip to Gradescope, and add all your teammates to the submission.")
    return 0


def init():
    root = Path.cwd()
    if shutil.which("git") is None:
        raise P3Error("git isn't installed or isn't on your PATH")
    made_repo = False
    top = gitops.toplevel(root)
    if top is None:
        gitops.init_repo(root)
        made_repo = True
    elif not gitops.same_dir(top, root):
        raise P3Error(f"p3 must be at the top of its own git repository, but this folder is inside the repository "
                      f"at {top}. Run `python -m p3 init` in a folder of its own, or at the top of that repository.")
    created = []
    for src in sorted(TEMPLATES.rglob("*")):
        if not src.is_file() or "__pycache__" in src.parts:
            continue
        rel = src.relative_to(TEMPLATES)
        rel = rel.with_name(RENAMED.get(rel.name, rel.name))
        dest = root / rel
        if dest.exists():
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dest)
        created.append(rel.as_posix())
    if made_repo:
        say("made a new git repository here")
    if created:
        say("added:\n  " + "\n  ".join(created))
    else:
        say("all files of the starter code are here already; nothing to add")
    say("Next: copy .env.example to .env and add your key, then run `python -m p3 doctor`.")
    return 0
