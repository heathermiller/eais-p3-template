"""`python -m p3 pack`: zip your last commit into submission.zip for Gradescope."""
import os
import zipfile
from collections import Counter
from pathlib import Path

from .common import (ZIP_NAME, P3Error, git, head, join_words, key_values, plural, refuse_tracked_env,
                     require_repo, say, some_ids, split_z, venv_folders)

MAX_FILES = 256              # Gradescope refused uploads of 256 or more files (measured 30 Nov 2026)
MAX_BYTES = 100 * 1000 * 1000


def size_text(n):
    if n >= 10e6:
        return f"{n / 1e6:.0f} MB"
    if n >= 0.1e6:
        return f"{n / 1e6:.1f} MB"
    return f"{max(1, round(n / 1e3))} KB"


def biggest_folder(weights):
    """The folder that holds most of `weights` ({path: weight}): we start at the biggest top folder and go down while
    one subfolder holds 90% or more of it. Returns (folder, weight), or (None, 0) if every file is at the top."""
    def total(prefix):
        return sum(w for p, w in weights.items() if p.startswith(prefix))

    def children(prefix):
        c = Counter()
        for p, w in weights.items():
            if p.startswith(prefix) and "/" in p[len(prefix):]:
                c[prefix + p[len(prefix):].split("/", 1)[0] + "/"] += w
        return c

    top = children("")
    if not top:
        return None, 0
    folder, weight = top.most_common(1)[0]
    while True:
        sub = children(folder)
        if not sub:
            return folder, weight
        child, w = sub.most_common(1)[0]
        if w < 0.9 * weight:
            return folder, weight
        folder, weight = child, w


def uncommitted(root):
    """(changed tracked files, new files) under this folder that aren't in the last commit."""
    changed = split_z(git(root, "diff", "-z", "--name-only", "--relative", "HEAD", "--", ".").stdout)
    new = split_z(git(root, "ls-files", "-z", "--others", "--exclude-standard", "--", ".").stdout)
    return changed, [f for f in new if f != ZIP_NAME]


def pack():
    root = Path.cwd()
    require_repo(root)
    last = head(root)
    if last is None:
        raise P3Error("Problem: your repository has no commits yet. Commit your work, then pack again.")
    changed, new = uncommitted(root)
    if changed or new:
        how = 'git commit -am "your message"' if not new else 'git add -A, then git commit -m "your message",'
        say(f"Warning: you have changes you haven't committed in {some_ids(changed + new, 5)}. We pack your last "
            f"commit, so those changes aren't in the zip. To include them, run {how} and pack again.")

    refuse_tracked_env(root, "pack again")
    out = root / ZIP_NAME
    part = root / (ZIP_NAME + ".part")
    try:
        git(root, "archive", "--format=zip", "-o", str(part), "HEAD")  # only this folder, when run in a subfolder
        os.replace(part, out)
    finally:
        part.unlink(missing_ok=True)
    with zipfile.ZipFile(out) as z:
        files = {i.filename: i.file_size for i in z.infolist() if not i.is_dir()}
        venvs = venv_folders(files)
        keys = key_values(root)
        with_key = [(n, keys[v]) for n in files for v in keys if v.encode("utf-8") in z.read(n)][:1]
    if venvs:
        out.unlink()
        raise P3Error(f"Problem: your last commit has the Python environment {join_words(venvs)}. Add "
                      f"{' '.join(venvs)} to .gitignore, run git rm -r --cached {' '.join(venvs)}, and commit, then "
                      f"pack again.")
    if with_key:
        out.unlink()
        name, where = with_key[0]
        raise P3Error(f"Problem: {name} in your last commit contains {where}. Remove the key from the file, commit, "
                      f"then pack again. If you ever pushed that commit, delete the key and make a new one.")
    size = out.stat().st_size
    say(f"Packed your last commit ({last[:7]}) into {ZIP_NAME}: {plural(len(files), 'file')}, {size_text(size)}.")
    ignored = split_z(git(root, "ls-files", "-z", "--others", "--ignored", "--exclude-standard", "--directory",
                          "--", ".").stdout)
    ignored = [p for p in ignored if p.rstrip("/") not in (ZIP_NAME, ZIP_NAME + ".part")]
    ignored = [p for p in ignored if not any(p != d and p.startswith(d) for d in ignored if d.endswith("/"))]
    if ignored:
        say(f"Left out because git ignores them: {some_ids(ignored, 8)}")
    too_big = False
    if len(files) >= MAX_FILES:
        too_big = True
        folder, n = biggest_folder({p: 1 for p in files})
        where = f", and {n:,} of your files are in {folder}" if folder else ""
        say(f"Warning: Gradescope refuses uploads of {MAX_FILES} or more files{where}.\n"
            f"Put that folder in one archive file, or keep it out of git and list it in data/manifest.jsonl with a "
            f"URL.")
    if size > MAX_BYTES:
        too_big = True
        folder, n = biggest_folder(files)
        where = f" {size_text(n)} of your files (before zipping) are in {folder}." if folder else ""
        say(f"Warning: Gradescope accepts at most 100 MB in one upload, and {ZIP_NAME} is {size_text(size)}.{where}\n"
            f"Keep large files out of git, and list them in data/manifest.jsonl with a URL where we can download "
            f"them.")
    if not too_big:
        say(f"Upload {ZIP_NAME} to Gradescope, and add your teammates to the submission.")
    return 0
