"""Shared pieces: messages, .env and your keys, JSON, and git."""
import datetime as _dt
import json
import os
import re
import shutil
import subprocess
import sys
import threading
from pathlib import Path

# The names p3 uses. p3 reads and writes them in the folder where you run it.
PREDICT = "system/predict.py"
SCORE = "score.py"
SPLITS = ("dev", "test", "test2")
SCORER_EXAMPLES = "scorer_examples.jsonl"
LOG = "log.csv"
LOG_HEADER = ["date", "commit", "label", "split", "cases", "partial", "mean_score", "correct", "cost_usd", "note"]
ZIP_NAME = "submission.zip"


class P3Error(Exception):
    """A problem the team can fix. The message is for students, and it starts with "Problem"."""


# ---- messages ---------------------------------------------------------------------------------------------------

def say(msg=""):
    """Print a message, with your key values replaced by [REDACTED]."""
    print(redact(msg), flush=True)


def plural(n, word, many=None):
    return f"{n:,} {word if n == 1 else (many or word + 's')}"


def join_words(items):
    """a, b and c"""
    items = [str(i) for i in items]
    if len(items) <= 1:
        return "".join(items)
    return ", ".join(items[:-1]) + " and " + items[-1]


def some_ids(ids, most=10):
    """The first `most` ids, separated by commas, and "and N more" for the rest."""
    ids = [str(i) for i in ids]
    shown = ", ".join(ids[:most])
    return shown + (f" and {len(ids) - most} more" if len(ids) > most else "")


_WARNED = set()   # the warnings we already printed in this run
_WARNED_LOCK = threading.Lock()


def warn_once(key, msg):
    """say(msg) the first time we see `key` in this run; predict may run in several threads."""
    with _WARNED_LOCK:
        if key in _WARNED:
            return
        _WARNED.add(key)
    say(msg)


# ---- cost -------------------------------------------------------------------------------------------------------

def cost_usd(response):
    """The cost in US dollars of one model call, from its response: `cost_usd` (the course app) or `usage.cost`
    (OpenRouter). Works on a response object of the OpenAI library and on a plain dict. 0.0 if there is no cost."""
    def field(x, name):
        return x.get(name) if isinstance(x, dict) else getattr(x, name, None)

    for value in (field(response, "cost_usd"), field(field(response, "usage"), "cost")):
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return float(value)
    warn_once("no cost in response", '  Warning: we found no cost in a model response, so we counted its cost as 0. '
                                     'See "Cost" in README.md.')
    return 0.0


# ---- time -------------------------------------------------------------------------------------------------------

def utc_now():
    return _dt.datetime.now(_dt.timezone.utc).replace(microsecond=0)


def run_id_of(date_text):
    """The run folder name for a date in log.csv: 2026-12-01T10:14:03Z becomes 2026-12-01T10-14-03."""
    return (date_text or "").strip().rstrip("Z").replace(":", "-")


# ---- .env and your keys -----------------------------------------------------------------------------------------

SECRET_NAME = re.compile(r"(KEY|TOKEN|SECRET|PASSWORD)$", re.I)
KEY_NAMES = ("OPENAI_API_KEY", "OPENROUTER_API_KEY")
MIN_KEY = 8


def read_env_file(path):
    """[(name, value)] from a .env file."""
    out = []
    text = Path(path).read_bytes().decode("utf-8-sig", errors="replace")
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[len("export "):]
        name, value = line.split("=", 1)
        name, value = name.strip(), value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        out.append((name, value))
    return out


def load_dotenv(root, environ=None):
    """Put the settings from .env into the environment. Settings that are already set win, and we skip empty values,
    because an empty OPENAI_BASE_URL breaks the OpenAI library."""
    env = os.environ if environ is None else environ
    path = Path(root) / ".env"
    if path.is_file():
        for name, value in read_env_file(path):
            if name and value and name not in env:
                env[name] = value


def key_values(root):
    """{value: where it is from} for your keys: each setting in .env named *KEY, *TOKEN, *SECRET or *PASSWORD, and
    OPENAI_API_KEY and OPENROUTER_API_KEY from the environment."""
    out = {}
    path = Path(root) / ".env"
    if path.is_file():
        for name, value in read_env_file(path):
            if SECRET_NAME.search(name) and len(value) >= MIN_KEY:
                out.setdefault(value, f"the value of {name} from your .env")
    for name in KEY_NAMES:
        value = os.environ.get(name, "")
        if len(value) >= MIN_KEY:
            out.setdefault(value, f"the value of {name} from your environment")
    return out


_KEYS = {}   # the key values of the folder we work in, so that redact() can hide them


def remember_keys(root):
    _KEYS.clear()
    _KEYS.update(key_values(root))


def redact(text):
    """Text with your key values replaced by [REDACTED]."""
    text = str(text)
    for value in sorted(_KEYS, key=len, reverse=True):
        text = text.replace(value, "[REDACTED]")
    return text


# ---- JSON -------------------------------------------------------------------------------------------------------

def _reject_constant(name):
    raise ValueError(f"{name} isn't allowed in JSON")


def json_loads(text):
    """json.loads that refuses NaN and Infinity."""
    return json.loads(text, parse_constant=_reject_constant)


def json_dumps(value):
    """One line of JSON; raises ValueError for NaN and Infinity."""
    return json.dumps(value, ensure_ascii=False, allow_nan=False)


def lines_of(text):
    """Lines split at \\n only (str.splitlines also splits inside JSON strings at U+2028 and U+2029)."""
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return [ln[:-1] if ln.endswith("\r") else ln for ln in lines]


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


# ---- git --------------------------------------------------------------------------------------------------------

FALLBACK_NAME = "p3 student"
FALLBACK_EMAIL = "p3-student@example.invalid"


def git(root, *args, check=True):
    if shutil.which("git") is None:
        raise P3Error("Problem: git isn't installed, or it isn't on your PATH. Install git, then run again.")
    r = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, encoding="utf-8",
                       errors="replace")
    if check and r.returncode != 0:
        raise P3Error(redact(f"Problem: git {' '.join(args)} failed:\n{(r.stderr or r.stdout).strip()}"))
    return r


def split_z(text):
    return [p for p in text.split("\0") if p]


def require_repo(root):
    if git(root, "rev-parse", "--show-toplevel", check=False).returncode != 0:
        raise P3Error("Problem: this folder isn't in a git repository. Run git init here, then run again.")


def head(root):
    r = git(root, "rev-parse", "--verify", "-q", "HEAD", check=False)
    return r.stdout.strip() if r.returncode == 0 else None


def changed_files(root, spec):
    """Files under `spec` that differ from the last commit, and new files that .gitignore allows, relative to
    `root`. Deleted files are left out."""
    if head(root) is None:
        files = split_z(git(root, "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", *spec).stdout)
    else:
        files = split_z(git(root, "diff", "-z", "--name-only", "--relative", "HEAD", "--", *spec).stdout)
        files += split_z(git(root, "ls-files", "-z", "--others", "--exclude-standard", "--", *spec).stdout)
    return sorted({f for f in files if (Path(root) / f).is_file()})


def is_env_file(path):
    """True for files that may hold keys: .env, .env.* (but not .env.example), .envrc, *.env and secrets.toml, in
    any case."""
    base = path.replace("\\", "/").rsplit("/", 1)[-1].lower()
    if base == ".env.example":
        return False
    return base in (".env", ".envrc", "secrets.toml") or base.startswith(".env.") or base.endswith(".env")


def venv_folders(files):
    """The Python environment folders (a folder with pyvenv.cfg in it, e.g. .venv/) among `files`."""
    out = set()
    for f in files:
        f = f.replace("\\", "/")
        if f == "pyvenv.cfg" or f.endswith("/pyvenv.cfg"):
            out.add(f[:-len("pyvenv.cfg")] or "./")
    return sorted(out)


def tracked_env_files(root):
    """The .env-like files that git already has in the last commit or the index, in this folder."""
    return [f for f in split_z(git(root, "ls-files", "-z", "--", ".").stdout) if is_env_file(f)]


def refuse_tracked_env(root, again):
    tracked = tracked_env_files(root)
    if tracked:
        them = "it" if len(tracked) == 1 else "them"
        raise P3Error(f"Problem: git already has {join_words(tracked)}, and .env files hold your keys. Run "
                      f"git rm --cached {' '.join(tracked)}, add {them} to .gitignore, and commit, then {again}. If "
                      f"you ever pushed {them}, delete the keys in {them} and make new ones.")


def file_holds(path, values, chunk=1 << 20):
    """The first of `values` (bytes) in the file, or None. We read the file in parts, so large files are fine."""
    if not values:
        return None
    overlap = max(len(v) for v in values) - 1
    tail = b""
    try:
        with open(path, "rb") as f:
            while True:
                part = f.read(chunk)
                if not part:
                    return None
                data = tail + part
                for v in values:
                    if v in data:
                        return v
                tail = data[-overlap:] if overlap > 0 else b""
    except OSError:
        return None


def guard(root, files):
    """Raise unless every file in `files` is safe to commit: no .env file, no Python environment folder, and no file
    with one of your keys."""
    env_files = [f for f in files if is_env_file(f)]
    if env_files:
        raise P3Error(f"Problem: {join_words(env_files)} would go into a commit, and .env files hold your keys. "
                      f"Add {'it' if len(env_files) == 1 else 'them'} to .gitignore (and run git rm --cached on "
                      f"{'it' if len(env_files) == 1 else 'them'} if git has {'it' if len(env_files) == 1 else 'them'} "
                      f"already), then run again. We don't commit .env files.")
    venvs = venv_folders(files)
    if venvs:
        raise P3Error(f"Problem: {join_words(venvs)} {'is a Python environment' if len(venvs) == 1 else 'are Python environments'}, "
                      f"and it would go into a commit. Add {' '.join(venvs)} to .gitignore, then run again. We don't "
                      f"commit Python environments.")
    keys = key_values(root)
    values = [v.encode("utf-8") for v in keys]
    for f in files:
        found = file_holds(Path(root) / f, values)
        if found is not None:
            raise P3Error(f"Problem: {f} contains {keys[found.decode('utf-8')]}. Remove the key from the file, then "
                          f"run again. We don't commit files that contain your key.")


def identity_args(root):
    """`git -c` settings for a computer where git has no name or email yet, so that commits still work."""
    args = []
    if not git(root, "config", "user.name", check=False).stdout.strip():
        args += ["-c", f"user.name={FALLBACK_NAME}"]
    if not git(root, "config", "user.email", check=False).stdout.strip():
        args += ["-c", f"user.email={FALLBACK_EMAIL}"]
    return args


def commit(root, spec, message):
    """Commit the changes under `spec`, and nothing else, after the guard, and return the commit. If nothing
    changed, we make no commit and return the last one."""
    guard(root, changed_files(root, spec))
    git(root, "add", "-A", "--", *spec)
    if head(root) is not None and git(root, "diff", "--cached", "--quiet", "--", *spec, check=False).returncode == 0:
        return head(root)
    # With paths after --, git commits only the changes under them, so a file that someone staged elsewhere in a
    # larger repository stays out of our commit.
    git(root, *identity_args(root), "commit", "-q", "--no-verify", "-m", message, "--", *spec)
    return head(root)


def stderr(msg):
    print(redact(msg), file=sys.stderr, flush=True)
