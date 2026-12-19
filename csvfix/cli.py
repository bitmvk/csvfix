"""Command-line interface:  csvfix profile|fix ...   (see ``csvfix --help``)."""
from __future__ import annotations

import argparse
import json
import os
import sys
from typing import List, Optional

import pandas as pd

from . import __version__
from .core import FIXES, Report, load_csv, profile_df
from .fix import clean_df

EXIT_OK, EXIT_ISSUES, EXIT_ERROR = 0, 1, 2


def render_text(report: Report, max_rows: int = 5) -> str:
    width = max([len(c.column) for c in report.columns] + [6]) + 2
    lines = [f"CSVFix report: {report.rows} rows, {len(report.columns)} columns, "
             f"{len(report.issues)} issues ({report.seconds}s)", "",
             f"{'column':<{width}}{'type':<8}issues"]
    for c in report.columns:
        counts = ", ".join(f"{k}={v}" for k, v in sorted(c.issue_counts.items())) or "-"
        lines.append(f"{c.column:<{width}}{c.type:<8}{counts}")

    groups: dict = {}
    for issue in report.issues:
        groups.setdefault((issue.category, issue.column), []).append(issue)
    if groups:
        lines.append("")
    for (category, column), found in sorted(groups.items()):
        rows = [str(i.row) for i in found if i.row is not None]
        more = f" (+{len(rows) - max_rows} more)" if len(rows) > max_rows else ""
        where = f"rows {', '.join(rows[:max_rows])}{more}" if rows else found[0].detail
        lines.append(f"[{category}] {column}: {len(found)} found, {where}")
        lines.append(f"    fix: {FIXES[category]}")
    return "\n".join(lines)


def cmd_profile(args: argparse.Namespace) -> int:
    report = profile_df(load_csv(args.csv_path), near=args.near)
    if args.output:
        with open(args.output, "w") as f:
            json.dump(report.to_dict(), f, indent=2)
    if args.format == "json":
        print(json.dumps(report.to_dict(), indent=2))
    else:
        print(render_text(report, args.max_rows))
        if args.output:
            print(f"\nFull report written to {args.output}")
    return EXIT_ISSUES if (args.strict and report.issues) else EXIT_OK


def cmd_fix(args: argparse.Namespace) -> int:
    if args.csv_path != "-" and os.path.abspath(args.csv_path) == os.path.abspath(args.output):
        print("csvfix: error: output must differ from the input file", file=sys.stderr)
        return EXIT_ERROR
    if os.path.exists(args.output) and not args.force:
        print(f"csvfix: error: {args.output} exists (use --force to overwrite)", file=sys.stderr)
        return EXIT_ERROR
    df = load_csv(args.csv_path)
    cleaned, log = clean_df(df, profile_df(df), dayfirst=args.dayfirst, impute=args.impute)
    cleaned.to_csv(args.output, index=False)
    print(f"Wrote {args.output}: {len(df)} -> {len(cleaned)} rows")
    for key, value in log.to_dict().items():
        print(f"  {key.replace('_', ' '):<26}{value}")
    print("Outliers are never changed automatically; run `csvfix profile` to review them.")
    if log.dates_skipped_ambiguous:
        print("Some dates are ambiguous (e.g. 03/04/2026); rerun with --dayfirst or --monthfirst.")
    return EXIT_OK


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="csvfix", description="Find silent data errors in CSV files and write a cleaned copy.")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command", required=True, metavar="{profile,fix}")

    p = sub.add_parser("profile", help="report data-quality issues (read-only)")
    p.add_argument("csv_path", help="CSV file, or - for stdin")
    p.add_argument("--near", action="store_true", help="also flag near-duplicate rows")
    p.add_argument("--max-rows", type=int, default=5, help="row numbers to list per issue (default 5)")
    p.add_argument("--format", choices=["text", "json"], default="text")
    p.add_argument("-o", "--output", help="also save the full report as JSON")
    p.add_argument("--strict", action="store_true", help="exit with code 1 if any issue is found (CI use)")
    p.set_defaults(func=cmd_profile)

    f = sub.add_parser("fix", help="write a cleaned copy (the input is never modified)")
    f.add_argument("csv_path", help="CSV file, or - for stdin")
    f.add_argument("-o", "--output", required=True, help="path for the cleaned CSV")
    f.add_argument("--force", action="store_true", help="overwrite the output if it exists")
    f.add_argument("--impute", action="store_true", help="fill blanks: median for numbers, mode otherwise")
    order = f.add_mutually_exclusive_group()
    order.add_argument("--dayfirst", dest="dayfirst", action="store_const", const=True,
                       help="read ambiguous dates as DD/MM")
    order.add_argument("--monthfirst", dest="dayfirst", action="store_const", const=False,
                       help="read ambiguous dates as MM/DD")
    f.set_defaults(func=cmd_fix, dayfirst=None)
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except BrokenPipeError:  # e.g. `csvfix profile x.csv | head`
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return EXIT_OK
    except (OSError, UnicodeError, pd.errors.ParserError, pd.errors.EmptyDataError) as exc:
        print(f"csvfix: error: {exc}", file=sys.stderr)
        return EXIT_ERROR


def run() -> None:
    sys.exit(main())
