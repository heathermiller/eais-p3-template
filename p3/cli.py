"""The command line: python -m p3 <command>."""
import argparse
import sys

from . import __version__
from .common import P3Error, redact


def build_parser():
    p = argparse.ArgumentParser(prog="python -m p3", description="The Project 3 tool for Engineering AI Systems.")
    p.add_argument("--version", action="version", version=f"p3 {__version__}")
    sub = p.add_subparsers(dest="command", metavar="<command>")

    r = sub.add_parser("run", help="run your system on a split, score it, save the run and add a row to log.csv")
    r.add_argument("--split", choices=["dev", "test", "test2"], help="which cases to run (default dev)")
    r.add_argument("--limit", type=int, help="run only the first N cases; the run counts as partial")
    r.add_argument("--ids", nargs="+", metavar="ID", help="run only these case ids; the run counts as partial")
    r.add_argument("--workers", type=int, help="cases to run at the same time in threads (default: workers in "
                                               "p3.toml, 1). Above 1, predict and score must be thread-safe.")
    r.add_argument("--resume", nargs="?", const="latest", metavar="RUN_ID",
                   help="finish a run that stopped (default: the newest one)")
    r.add_argument("--label", help='the version column in log.csv (default: label in p3.toml, "simple version")')
    r.add_argument("--note", default="", help="the note column in log.csv")

    sub.add_parser("scorer-check", help="run score.py on scorer_examples.jsonl")
    f = sub.add_parser("freeze", help="check your cases and save the hash of your test set")
    f.add_argument("--force", action="store_true", help="freeze a test set that changed after you froze it")
    sub.add_parser("check", help="check your files, log.csv, run folders, inputs and frozen test set")
    pk = sub.add_parser("pack", help="make submission.zip with your files and your git history")
    pk.add_argument("--confirm-not-live-keys", action="store_true",
                    help="pack although your git history has text like an API key (sk-...), which you confirm "
                         "isn't a live key; we record this in pack.json")
    sub.add_parser("init", help="add the files of the starter code that are missing here")
    sub.add_parser("doctor", help="check your Python, git, settings and keys")
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        if args.command == "run":
            if args.workers is not None and args.workers < 1:
                raise P3Error("--workers must be at least 1")
            from .runner import run
            run(split=args.split, limit=args.limit, ids=args.ids, workers=args.workers, resume=args.resume,
                label=args.label, note=args.note)
            return 0
        if args.command == "scorer-check":
            from .runner import scorer_check
            return scorer_check()
        if args.command == "freeze":
            from .checks import freeze
            return freeze(force=args.force)
        if args.command == "check":
            from .checks import check
            return 1 if check().problems else 0
        if args.command == "pack":
            from .pack import pack
            return pack(confirm_not_live_keys=args.confirm_not_live_keys)
        if args.command == "init":
            from .pack import init
            return init()
        if args.command == "doctor":
            from .checks import doctor
            return doctor()
        build_parser().print_help()
        return 2
    except P3Error as e:
        print(redact(f"p3: {e}"), file=sys.stderr)
        return 1
