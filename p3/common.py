"""Shared pieces: the repository's settings, file formats, hashes and messages."""
import datetime as _dt
import hashlib
import socket
import tempfile
import json
import os
import re
import sys
from pathlib import Path

LOG_HEADER = ["run_id", "date_utc", "commit", "version", "split", "cases", "partial", "score_mean", "cost_usd",
              "model", "note"]
SPLITS = ("dev", "test", "test2")
FROZEN_SPLITS = ("test", "test2")   # frozen at Milestone 1; test2 is the optional second, harder test set
SOURCES = ("public", "own", "generated")
LABEL_CHECKED = ("no", "ok", "fixed")
CASE_KEYS = ("id", "input", "expected", "source", "label_checked")
MANIFEST_KEYS = ("path", "sha256", "origin", "date")
MAX_FILE_BYTES = 50 * 1000 * 1000   # about 50 MB, GitHub's warning size
SCORE_TOLERANCE = 1e-6

DEFAULTS = {
    "predict": "system/predict.py",
    "command": None,
    "setup_command": None,
    "score": "score.py",
    "model": "",
    "label": "simple version",
    "workers": 1,
    "timeout_s": 600,
    "frozen_test_sha256": "",
    "frozen_test2_sha256": "",
    "freeze_history": [],
}


class P3Error(Exception):
    """A problem the team can fix. The message is for students."""


# ---- messages ---------------------------------------------------------------------------------------------------

def say(msg=""):
    print(msg, flush=True)


def warn(msg):
    print(f"warning: {msg}", file=sys.stderr, flush=True)


# ---- time ---------------------------------------------------------------------------------------------------------

def utc_now():
    return _dt.datetime.now(_dt.timezone.utc).replace(microsecond=0)


def utc_text(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


# ---- the repository and its settings --------------------------------------------------------------------------

def find_root(start=None):
    """The nearest folder at or above `start` that holds p3.toml, or None."""
    here = Path(start or os.getcwd()).resolve()
    for d in (here, *here.parents):
        if (d / "p3.toml").is_file():
            return d
    return None


def require_root(start=None):
    root = find_root(start)
    if root is None:
        raise P3Error("p3.toml isn't in this folder or any folder above it. Run p3 from the top folder of your "
                      "repository, or run `python -m p3 init` there first.")
    return root


_KEY = re.compile(r"^([A-Za-z0-9_-]+)\s*=\s*(.*)$")


def parse_toml(text):
    """Parse the small part of TOML that p3.toml uses.

    We parse it ourselves because Python 3.10 has no TOML reader. Supported: comments, [section] headers,
    and key = value with a "string", a 'string', an integer, a float, true or false, or a one-line [array] of those.
    """
    data, table = {}, None
    for n, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("["):
            m = re.match(r"^\[\s*([A-Za-z0-9_.-]+)\s*\]\s*(#.*)?$", line)
            if not m:
                raise P3Error(f"p3.toml line {n}: can't read the section name in {raw!r}")
            table = data.setdefault(m.group(1), {})
            continue
        m = _KEY.match(line)
        if not m:
            raise P3Error(f"p3.toml line {n}: expected key = value, found {raw!r}")
        try:
            value, rest = _toml_value(m.group(2))
        except ValueError as e:
            raise P3Error(f"p3.toml line {n}: {e}") from None
        if rest.strip() and not rest.strip().startswith("#"):
            raise P3Error(f"p3.toml line {n}: unexpected text after the value: {rest.strip()!r}")
        (table if table is not None else data)[m.group(1)] = value
    return data


def _toml_value(s):
    s = s.lstrip()
    if s.startswith('"'):
        out, i = [], 1
        esc = {'"': '"', "\\": "\\", "n": "\n", "t": "\t", "r": "\r"}
        while i < len(s):
            c = s[i]
            if c == "\\" and i + 1 < len(s) and s[i + 1] in esc:
                out.append(esc[s[i + 1]])
                i += 2
                continue
            if c == '"':
                return "".join(out), s[i + 1:]
            out.append(c)
            i += 1
        raise ValueError("a string is missing its closing quote")
    if s.startswith("'"):
        end = s.find("'", 1)
        if end < 0:
            raise ValueError("a string is missing its closing quote")
        return s[1:end], s[end + 1:]
    if s.startswith("["):
        items, rest = [], s[1:]
        while True:
            rest = rest.lstrip()
            if rest.startswith("]"):
                return items, rest[1:]
            item, rest = _toml_value(rest)
            items.append(item)
            rest = rest.lstrip()
            if rest.startswith(","):
                rest = rest[1:]
            elif not rest.startswith("]"):
                raise ValueError("expected , or ] in an array (arrays must fit on one line)")
    m = re.match(r"^(true|false)\b", s)
    if m:
        return m.group(1) == "true", s[m.end():]
    m = re.match(r"^[+-]?\d[\d_]*(\.\d+)?([eE][+-]?\d+)?", s)
    if m:
        t = m.group(0).replace("_", "")
        return (float(t) if (m.group(1) or m.group(2)) else int(t)), s[m.end():]
    raise ValueError(f"can't read the value {s.strip()!r}; put text in double quotes")


def check_command_form(cfg, windows=None):
    windows = os.name == "nt" if windows is None else windows
    for key in ("command", "setup_command"):
        if windows and isinstance(cfg.get(key), str):
            raise P3Error(f'p3.toml: on Windows, write {key} as a list of words, e.g. '
                          f'["node", "system/predict.js"], because we can\'t split text safely there')


def load_config(root):
    path = Path(root) / "p3.toml"
    cfg = dict(DEFAULTS)
    cfg.update(parse_toml(path.read_text(encoding="utf-8")))
    for key in ("workers", "timeout_s"):
        if isinstance(cfg[key], bool) or not isinstance(cfg[key], int) or cfg[key] < 1:
            raise P3Error(f"p3.toml: {key} must be a whole number of at least 1")
    for key in ("predict", "score", "model", "label", "frozen_test_sha256", "frozen_test2_sha256"):
        if not isinstance(cfg[key], str):
            raise P3Error(f"p3.toml: {key} must be text in double quotes")
    if not (isinstance(cfg["freeze_history"], list) and all(isinstance(x, str) for x in cfg["freeze_history"])):
        raise P3Error("p3.toml: freeze_history must be a list of text; p3 freeze --force writes it")
    for key in ("command", "setup_command"):
        v = cfg[key]
        if v is not None and not (isinstance(v, str) or (isinstance(v, list) and v and
                                                          all(isinstance(x, str) for x in v))):
            raise P3Error(f'p3.toml: {key} must be a list of words, e.g. ["node", "system/predict.js"], or text, '
                          f'e.g. "node system/predict.js"')
    check_command_form(cfg)
    return cfg


def toml_value(value):
    if isinstance(value, list):
        return "[" + ", ".join(toml_value(v) for v in value) + "]"
    return json.dumps(value, ensure_ascii=False)  # a JSON string is a valid TOML basic string


def set_config_values(root, values):
    """Set top-level keys in p3.toml in one atomic write, keeping the rest of the file as it is.

    A key that is already there (or commented out with #) is replaced in place if it is above the first [section];
    otherwise we add it just above the first [section], so it stays a top-level setting."""
    path = Path(root) / "p3.toml"
    lines = path.read_text(encoding="utf-8").split("\n")
    first_section = next((i for i, ln in enumerate(lines) if ln.strip().startswith("[")), len(lines))
    for key, value in values.items():
        new = f"{key} = {toml_value(value)}"
        pattern = re.compile(rf"^[ \t]*#?[ \t]*{re.escape(key)}[ \t]*=")
        hit = next((i for i in range(first_section) if pattern.match(lines[i])), None)
        if hit is not None:
            lines[hit] = new
        else:
            at = first_section
            while at > 0 and not lines[at - 1].strip():
                at -= 1
            lines.insert(at, new)
            first_section += 1
    atomic_write_text(path, "\n".join(lines))


TEMP_MARK = ".p3-"   # every temporary file p3 writes is named .<file>.p3-<random>.tmp, next to <file>


def atomic_write_bytes(path, data):
    """Write a file in one step: a temporary file in the same folder, then os.replace."""
    path = Path(path)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}{TEMP_MARK}", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def atomic_write_text(path, text):
    atomic_write_bytes(path, text.encode("utf-8"))


# ---- keys -------------------------------------------------------------------------------------------------------

KEY_PATTERN = re.compile(r"(?<![A-Za-z0-9_-])sk-[A-Za-z0-9_-]{20,}")
KEY_PATTERN_BYTES = re.compile(KEY_PATTERN.pattern.encode())


def current_key():
    """The OPENAI_API_KEY value, if it is long enough to search for."""
    key = os.environ.get("OPENAI_API_KEY", "")
    return key if len(key) >= 8 else ""


SECRET_NAME = re.compile(r"(KEY|TOKEN|SECRET|PASSWORD)$", re.I)


def secret_values():
    """Values of environment variables named like *KEY, *TOKEN, *SECRET or *PASSWORD, 12 characters or longer,
    except names with PUBLIC in them (e.g. a publishable key meant to be shared)."""
    vals = {v for k, v in os.environ.items()
            if SECRET_NAME.search(k) and "PUBLIC" not in k.upper() and len(v) >= 12}
    key = current_key()
    if key:
        vals.add(key)
    return sorted(vals, key=len, reverse=True)


def redact(text):
    """Text with secret values from the environment and anything like an OpenAI key replaced by [REDACTED]."""
    text = str(text)
    for v in secret_values():
        text = text.replace(v, "[REDACTED]")
    return KEY_PATTERN.sub("[REDACTED]", text)


def file_has_current_key(path):
    key = current_key()
    if not key:
        return False
    try:
        return key.encode() in Path(path).read_bytes()
    except OSError:
        return False


def file_has_key_pattern(path):
    try:
        return bool(KEY_PATTERN_BYTES.search(Path(path).read_bytes()))
    except OSError:
        return False


# ---- files ------------------------------------------------------------------------------------------------------

def sha256_file(path):
    """sha256 of a text or binary file. For a text file we first change Windows line ends to \\n, so the hash is
    the same on every computer."""
    data = Path(path).read_bytes()
    if b"\0" not in data[:8192]:
        data = data.replace(b"\r\n", b"\n")
    return hashlib.sha256(data).hexdigest()


def sha256_raw(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _reject_constant(name):
    raise ValueError(f"{name} isn't allowed in JSON")


def json_loads(text):
    """json.loads that refuses NaN and Infinity."""
    return json.loads(text, parse_constant=_reject_constant)


def json_dumps(value, **kw):
    """json.dumps that refuses NaN and Infinity."""
    return json.dumps(value, ensure_ascii=False, allow_nan=False, **kw)


def physical_lines(text):
    """Lines split at \\n only (str.splitlines also splits inside JSON strings at U+2028 and U+2029)."""
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return [ln[:-1] if ln.endswith("\r") else ln for ln in lines]


def read_jsonl(path):
    """[(line number, object)] and [problem messages] for a JSON Lines file. Blank lines are allowed."""
    rows, problems = [], []
    name = Path(path).as_posix()
    try:
        text = Path(path).read_bytes().decode("utf-8-sig")
    except UnicodeDecodeError:
        return [], [f"{name}: not UTF-8 text"]
    for n, line in enumerate(physical_lines(text), 1):
        if not line.strip():
            continue
        try:
            rows.append((n, json_loads(line)))
        except json.JSONDecodeError as e:
            problems.append(f"{name} line {n}: not valid JSON ({e.msg})")
        except ValueError as e:
            problems.append(f"{name} line {n}: {e}")
    return rows, problems


def read_json(path):
    """The JSON value in a file; raises ValueError (with a message) if it isn't valid JSON."""
    try:
        return json_loads(Path(path).read_bytes().decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as e:
        raise ValueError(f"{Path(path).name} isn't valid JSON ({e})") from None


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def write_json(path, value):
    atomic_write_text(path, json_dumps(value, indent=2) + "\n")


def scores_differ(a, b):
    """The one comparison we use for "a different score in the two runs"."""
    return float(a) != float(b)


def load_dotenv(root, environ=None):
    """Put the settings from .env into the environment. Settings that are already set win, and empty values are
    skipped, because an empty OPENAI_BASE_URL breaks the OpenAI library. Returns the names we set."""
    env = os.environ if environ is None else environ
    path = Path(root) / ".env"
    set_names = []
    if not path.is_file():
        return set_names
    for name, value in read_env_file(path):
        if name and value and name not in env:
            env[name] = value
            set_names.append(name)
    return set_names


def read_env_file(path):
    out = []
    for line in physical_lines(Path(path).read_bytes().decode("utf-8-sig", errors="replace")):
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


# ---- the lock ---------------------------------------------------------------------------------------------------

LOCK = "runs/.p3.lock"


class Lock:
    """runs/.p3.lock, held for the whole of `run`, `freeze` and `pack`, so two of them never change the
    repository at the same time. We never remove someone else's lock; the message says how to check and delete it."""

    def __init__(self, root, command):
        self.path = Path(root) / LOCK
        self.command = command
        self.held = False

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
        except FileExistsError:
            raise P3Error(self._busy_message()) from None
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"pid": os.getpid(), "host": socket.gethostname(), "command": self.command,
                       "started_utc": utc_text(utc_now())}, f)
        self.held = True
        return self

    def __exit__(self, *exc):
        self.release()

    def release(self):
        if self.held:
            self.path.unlink(missing_ok=True)
            self.held = False

    def _info(self):
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _busy_message(self):
        info = self._info()
        pid = info.get("pid", "?")
        who = (f"p3 {info.get('command', '?')} (process {pid} on computer {info.get('host', '?')}, started "
               f"{info.get('started_utc', '?')} UTC)")
        return (f"{who} is using this repository, or it stopped without removing {LOCK}.\n"
                f"Wait for it to finish. To confirm that the process has ended, on that computer run "
                f"`ps -p {pid}` (Linux or macOS; it lists nothing once the process has ended) or "
                f"`tasklist /FI \"PID eq {pid}\"` (Windows). If it has ended, delete {LOCK} and try again.")
