"""The command line: python -m p3 run, and python -m p3 pack."""
import argparse

from . import __version__
from .common import P3Error, stderr


def build_parser():
    p = argparse.ArgumentParser(prog="python -m p3", description="The Project 3 tool for Engineering AI Systems.")
    p.add_argument("--version", action="version", version=f"p3 {__version__}")
    sub = p.add_subparsers(dest="command", metavar="<command>")
    r = sub.add_parser("run", help="run and score every case, save the run, add a line to log.csv, and commit")
    r.add_argument("--split", choices=["dev", "test", "test2"], default="dev", help="which cases to run (default dev)")
    r.add_argument("--limit", type=int, metavar="N",
                   help="run only the first N cases; the run counts as partial if that leaves out any case")
    r.add_argument("--ids", nargs="+", metavar="ID",
                   help="run only these case ids; the run counts as partial if they leave out any case")
    r.add_argument("--label", default="simple version",
                   help='the label column in log.csv: the version you run (default "simple version")')
    r.add_argument("--note", default="", help="the note column in log.csv")
    r.add_argument("--workers", type=int, default=1, metavar="N",
                   help="cases to run at the same time, in threads (default 1). Above 1, your predict and score "
                        "must be safe to call from several threads at once.")
    sub.add_parser("pack", help="zip your last commit into submission.zip for Gradescope")
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        if args.command == "run":
            from .runner import run
            return run(split=args.split, limit=args.limit, ids=args.ids, label=args.label, note=args.note,
                       workers=args.workers)
        if args.command == "pack":
            from .pack import pack
            return pack()
        build_parser().print_help()
        return 2
    except P3Error as e:
        stderr(str(e))
        return 1
