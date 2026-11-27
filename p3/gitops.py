"""Git: commits before and after a run, with the guards against committing keys and large files."""
import os
import re
import shutil
import subprocess
from pathlib import Path

from .common import (KEY_PATTERN_BYTES, LOCK, MAX_FILE_BYTES, TEMP_MARK, P3Error, file_has_key_pattern,
                     read_env_file, redact, secret_values, warn)

FALLBACK_NAME = "p3 student"
FALLBACK_EMAIL = "p3-student@example.invalid"
SECRET_VAR = re.compile(r"(KEY|TOKEN|SECRET|PASSWORD)$", re.I)
ZERO = "0" * 40


def is_secret_path(path):
    """True for files that may hold keys: .env, .env.* (but not .env.example), .envrc, *.env and secrets.toml.
    Case doesn't matter, because Windows and macOS ignore it."""
    base = path.replace("\\", "/").rsplit("/", 1)[-1]
    if base == ".env.example":
        return False
    b = base.lower()
    return b in (".env", ".envrc", "secrets.toml") or b.startswith(".env.") or b.endswith(".env")


def git(root, *args, check=True, input_text=None):
    if shutil.which("git") is None:
        raise P3Error("git isn't installed or isn't on your PATH")
    r = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, encoding="utf-8",
                       errors="replace", input=input_text)
    if check and r.returncode != 0:
        raise P3Error(redact(f"git {' '.join(args)} failed:\n{(r.stderr or r.stdout).strip()}"))
    return r


def split_z(text):
    return [p for p in text.split("\0") if p]


def is_repo(root):
    return git(root, "rev-parse", "--show-toplevel", check=False).returncode == 0


def toplevel(root):
    r = git(root, "rev-parse", "--show-toplevel", check=False)
    return Path(r.stdout.strip()).resolve() if r.returncode == 0 else None


def same_dir(a, b):
    return os.path.normcase(str(Path(a).resolve())) == os.path.normcase(str(Path(b).resolve()))


def require_top(root):
    """Refuse unless the folder with p3.toml is the top folder of its own git repository."""
    top = toplevel(root)
    if top is None:
        raise P3Error("this folder isn't a git repository. Run `python -m p3 init` (or `git init`) first.")
    if not same_dir(top, root):
        raise P3Error(f"p3 must be at the top of its own git repository. p3.toml is in {root}, but the git "
                      f"repository starts at {top}. Run `git init` in {root}, or move your project to the top "
                      f"of the repository.")


def head(root):
    r = git(root, "rev-parse", "--verify", "-q", "HEAD", check=False)
    return r.stdout.strip() if r.returncode == 0 else None


def commit_exists(root, sha):
    if not re.fullmatch(r"[0-9a-f]{7,40}", sha or ""):
        return False
    return git(root, "cat-file", "-e", f"{sha}^{{commit}}", check=False).returncode == 0


def identity_args(root):
    """Extra `git -c` settings when the user has no git name or email, so commits still work."""
    args = []
    if not git(root, "config", "user.name", check=False).stdout.strip():
        args += ["-c", f"user.name={FALLBACK_NAME}"]
    if not git(root, "config", "user.email", check=False).stdout.strip():
        args += ["-c", f"user.email={FALLBACK_EMAIL}"]
    return args


def pathspec(include=(".",), exclude=(), root=None):
    """A git pathspec: the paths to include, never the lock file, and the folders to leave out.

    With `root`, we name the lock file only if .gitignore doesn't exclude it already, because `git add` refuses a
    pathspec that names an ignored file."""
    lock = [] if root is not None and git(root, "check-ignore", "-q", LOCK, check=False).returncode == 0 else \
        [f":(exclude){LOCK}"]
    return [*include, *lock, *(f":(exclude){e}" for e in exclude)]


def files_to_commit(root, spec):
    """Files that `git add -A -- <spec>` puts in the index: tracked files and new files .gitignore allows."""
    return split_z(git(root, "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", *spec).stdout)


def changed_files(root, spec):
    """Files in `spec` that differ from HEAD, and new files (all files if there is no commit yet)."""
    if head(root) is None:
        return files_to_commit(root, spec)
    changed = split_z(git(root, "diff", "-z", "--name-only", "HEAD", "--", *spec).stdout)
    new = split_z(git(root, "ls-files", "-z", "--others", "--exclude-standard", "--", *spec).stdout)
    return sorted(set(changed) | set(new))


def guard(root, spec):
    """Raise if a commit of `spec` would include a file that may hold a key, a file with a key in it, or a file over
    the size limit. We check the names and sizes of all files in the commit and the contents of the changed ones."""
    root = Path(root)
    files = files_to_commit(root, spec)
    secrets = [p for p in files if is_secret_path(p)]
    if secrets:
        tracked = set(split_z(git(root, "ls-files", "-z", "--", *secrets).stdout))
        lines = [f"{p} ({'already in git' if p in tracked else 'not in .gitignore'})" for p in secrets]
        raise P3Error("p3 won't commit a file that may hold your API key:\n  " + "\n  ".join(lines) +
                      "\nAdd it to .gitignore, and run `git rm --cached <file>` if git already has it. "
                      "If you ever pushed it, make a new key and delete the old one.")
    large = []
    for p in files:
        f = root / p
        try:
            if f.is_file() and not f.is_symlink() and f.stat().st_size > MAX_FILE_BYTES:
                large.append((p, f.stat().st_size))
        except OSError:
            pass
    if large:
        lines = [f"{p} ({size / 1e6:.0f} MB)" for p, size in large]
        raise P3Error(f"p3 won't commit files over {MAX_FILE_BYTES // 1_000_000} MB:\n  " + "\n  ".join(lines) +
                      "\nAdd them to .gitignore (run `git rm --cached <file>` if git already has them), and list "
                      "them in data/manifest.jsonl with their sha256 and a URL where we can download them.")
    check_contents(root, changed_files(root, spec))


WARN_ONLY = ("runs/", "data/inputs/")  # outputs and saved inputs may hold text like sk-... by chance
WARN_ONLY_FILES = ("data/dev.jsonl", "data/test.jsonl", "data/test2.jsonl", "scorer_examples.jsonl")


def pattern_only_warns(path, pack=False):
    """True where text like sk-... gets only a warning: model outputs and saved inputs, and during run and freeze
    also the cases and scorer examples. At pack time (`pack`), the cases and scorer examples need
    --confirm-not-live-keys, because the zip and the bundle carry them to us. An exact key value is fatal
    everywhere."""
    return path.startswith(WARN_ONLY) or (not pack and path in WARN_ONLY_FILES)


def check_contents(root, files, confirm=False, pack=False):
    """Raise if a file holds one of your key values (anywhere), or text like an API key (sk-...) outside the
    places where pattern_only_warns(path, pack) is true, unless `confirm` (pack --confirm-not-live-keys). `pack` is
    true only when p3 pack calls. Raise if .env.example has a value for a key. Returns the files with text like a
    key, for pack.json."""
    root = Path(root)
    readable = [p for p in files if (root / p).is_file() and not (root / p).is_symlink()]
    secrets = [v.encode() for v in secret_values()]
    exact = [p for p in readable if file_has_any(root / p, secrets)]
    if exact:
        raise P3Error("these files hold one of your keys (the value of OPENAI_API_KEY, or of another setting named "
                      "*KEY, *TOKEN, *SECRET or *PASSWORD):\n  " + "\n  ".join(exact) +
                      "\nRemove the key from them. Keep keys only in .env, which git ignores.")
    pattern = [p for p in readable if file_has_key_pattern(root / p)]
    fatal = [p for p in pattern if not pattern_only_warns(p, pack)]
    if fatal and not confirm:
        hint = (" If none of it is a live key, you can hand in with `python -m p3 pack --confirm-not-live-keys`; we "
                "record that in pack.json in the zip." if pack else "")
        raise P3Error("these files hold text that looks like an API key (sk-...):\n  " + "\n  ".join(fatal) +
                      "\nRemove the key from them. Keep keys only in .env, which git ignores." + hint)
    for p in pattern:
        warn_once(f"{p} holds text that looks like an API key (sk-...). If it is a real key, delete it in your "
                  f"OpenAI or OpenRouter account and make a new one.")
    example = root / ".env.example"
    if ".env.example" in files and example.is_file():
        filled = [n for n, v in read_env_file(example) if v and SECRET_VAR.search(n)]
        if filled:
            raise P3Error(".env.example must list only the names of your keys, without values. Empty these: " +
                          ", ".join(filled))
    return pattern


_WARNED = set()


def warn_once(msg):
    if msg not in _WARNED:
        _WARNED.add(msg)
        warn(msg)


def file_has_any(path, values):
    if not values:
        return False
    try:
        data = Path(path).read_bytes()
    except OSError:
        return False
    return any(v in data for v in values)


# The temporary files p3 writes, and only those: .<file>.p3-<random>.tmp and the zip that pack writes.
TEMP_PATTERNS = (f".*{TEMP_MARK}*.tmp", f"runs/*/.*{TEMP_MARK}*.tmp", ".submission-*.zip.part")


def remove_temp_files(root):
    """Delete temporary files that a p3 which stopped early may have left (we hold the lock). We never delete a
    file git tracks, or a file whose name p3 doesn't use."""
    root = Path(root)
    found = [f for pattern in TEMP_PATTERNS for f in root.glob(pattern) if f.is_file() and not f.is_symlink()]
    if not found:
        return
    rels = [f.relative_to(root).as_posix() for f in found]
    tracked = set(split_z(git(root, "ls-files", "-z", "--", *rels).stdout))  # the index, also before a commit
    for f, rel in zip(found, rels):
        if rel not in tracked:
            f.unlink(missing_ok=True)


def commit_all(root, message, exclude=()):
    """Commit every change that .gitignore allows, except the `exclude` folders, after the guards.
    Returns the new HEAD."""
    remove_temp_files(root)
    spec = pathspec(exclude=exclude, root=root)
    guard(root, spec)
    if exclude and head(root):
        git(root, "reset", "-q", "--", *exclude)  # nothing in the left-out folders stays staged
    git(root, "add", "-A", "--", *spec)
    if git(root, "diff", "--cached", "--quiet", check=False).returncode != 0 or head(root) is None:
        git(root, *identity_args(root), "commit", "-q", "--allow-empty", "-m", message)
    return head(root)


def commit_paths(root, paths, message):
    """Commit only `paths` (used after a run for its folder and log.csv, and by freeze)."""
    remove_temp_files(root)
    spec = pathspec(include=paths, root=root)
    guard(root, spec)
    git(root, "add", "-A", "--", *spec)
    if git(root, "diff", "--cached", "--quiet", "--", *spec, check=False).returncode != 0:
        git(root, *identity_args(root), "commit", "-q", "-m", message, "--", *spec)
    return head(root)


def dirty_paths(root, spec):
    """Paths in `spec` with changes that aren't committed (new files included, ignored files not)."""
    out = split_z(git(root, "status", "--porcelain", "-z", "--untracked-files=all", "--", *spec).stdout)
    paths, skip = [], False
    for entry in out:
        if skip:  # the second name of a rename
            skip = False
            continue
        if entry[:1] in "RC":
            skip = True
        paths.append(entry[3:])
    return paths


def is_dirty(root):
    return bool(dirty_paths(root, pathspec()))


def pinned_refs(root):
    """{ref: sha} for HEAD, the branches and the tags, resolved once. We scan and bundle exactly these."""
    out = {}
    h = head(root)
    if h:
        out["HEAD"] = h
    for line in git(root, "for-each-ref", "--format=%(objectname) %(refname)", "refs/heads", "refs/tags").stdout \
            .splitlines():
        sha, _, ref = line.partition(" ")
        if sha and ref:
            out[ref] = sha
    return out


def reachable_commits(root, shas):
    """Every commit in the history of `shas`."""
    if not shas:
        return set()
    return set(git(root, "rev-list", *sorted(set(shas)), "--").stdout.split())


def header_path(line):
    """The path in a "--- a/x" or "+++ b/x" line, or None for /dev/null. Git ends a path that has a space with a
    tab, and we drop that and any CR."""
    name = line[4:].rstrip(b"\r\n").rstrip(b"\t\r").decode("utf-8", "replace")
    if len(name) >= 2 and name[0] == name[-1] == '"':
        name = name[1:-1]
    if name == "/dev/null":
        return None
    return name[2:] if name[:2] in ("a/", "b/") else name


def history_content(root, shas):
    """(exact, pattern) as [(path, commit)] for commits in the history of `shas` that add or remove one of your key
    values (exact) or text like an API key, sk-... (pattern).

    We read `git log -p` once, as bytes, with binary files as text, and search it here, so the keys never go on a
    command line."""
    if not shas:
        return [], []
    secrets = [v.encode() for v in secret_values()]
    exact, pattern = {}, {}
    cmd = ["git", "-C", str(root), "-c", "core.quotePath=false", "log", "-p", "-m", "--text", "--no-ext-diff",
           "--no-color", "--format=%x01%H", *sorted(set(shas)), "--"]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    commit = path = old_path = None
    in_header = False  # between "diff --git" and the first "@@": the lines that name the file
    for line in proc.stdout:
        if line.startswith(b"\x01"):
            commit, path, in_header = line[1:41].decode(), None, False
        elif line.startswith(b"diff --git "):
            path = old_path = None
            in_header = True
        elif in_header and line.startswith(b"@@"):
            in_header = False
        elif in_header and line.startswith((b"--- ", b"+++ ")):
            name = header_path(line)
            if line.startswith(b"--- "):
                old_path = name
            else:
                path = name or old_path  # a deleted file has +++ /dev/null
        elif not in_header and line[:1] in (b"+", b"-") and (path or old_path):
            where = (path or old_path, commit)
            if any(v in line for v in secrets):
                exact.setdefault(where, None)
            elif KEY_PATTERN_BYTES.search(line):
                pattern.setdefault(where, None)
    proc.wait()
    if proc.returncode != 0:
        raise P3Error("git log failed while we read your history")
    return list(exact), [h for h in pattern if h not in exact]


def history_problems(root, shas):
    """[(path, commit, reason)] for files in the history of `shas` that may hold a key, or that are over the size
    limit. We read every commit's changes, merges included, with NUL between names."""
    if not shas:
        return []
    out = git(root, "log", "-z", "-m", "--no-renames", "--raw", "--no-abbrev", "--format=%x01%H",
              *sorted(set(shas)), "--").stdout
    found, blobs, commit = [], {}, None
    tokens = out.split("\0")
    i = 0
    while i < len(tokens):
        t = tokens[i].strip("\n")
        i += 1
        if t.startswith("\x01"):
            commit = t[1:41]
            rest = t[41:].lstrip("\n")
            if not rest.startswith(":"):
                continue
            t = rest
        if t.startswith(":") and i < len(tokens):
            fields = t[1:].split()
            path = tokens[i]
            i += 1
            if len(fields) >= 5 and fields[4] != "D":
                if is_secret_path(path):
                    found.append((path, commit, "may hold a key"))
                if fields[3] != ZERO:
                    blobs.setdefault(fields[3], (path, commit))
    if blobs:
        r = git(root, "cat-file", "--batch-check=%(objectname) %(objecttype) %(objectsize)",
                input_text="\n".join(blobs) + "\n")
        for line in r.stdout.splitlines():
            parts = line.split()
            if len(parts) == 3 and parts[1] == "blob" and int(parts[2]) > MAX_FILE_BYTES:
                path, commit = blobs[parts[0]]
                found.append((path, commit, f"is {int(parts[2]) / 1e6:.0f} MB"))
    seen, unique = set(), []
    for item in found:
        if (item[0], item[2]) not in seen:
            seen.add((item[0], item[2]))
            unique.append(item)
    return unique


def init_repo(root):
    r = git(root, "init", "-b", "main", check=False)
    if r.returncode != 0:  # git older than 2.28 has no -b
        git(root, "init")
