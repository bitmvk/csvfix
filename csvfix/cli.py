"""Command line:  csvfix check | sanitize | correct   (see ``csvfix --help``)."""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from collections import Counter
from typing import Dict, List, Optional, Sequence, Tuple

from . import __version__
from .rules import (ALL_RULES, CORRECT_RULES, SANITIZE_RULES, Issue, Proposal, apply, check,
                    column_kind, find)
from .table import CsvFixError, Table, check_output, load_table, save_table, write_file

EXIT_OK, EXIT_ISSUES, EXIT_ERROR = 0, 1, 2

RULES_FOR = {"check": ALL_RULES, "sanitize": SANITIZE_RULES, "correct": CORRECT_RULES}
DESCRIPTIONS = {
    "sanitize": {
        "spaces": "trim spaces around values",
        "missing": "N/A, null, - ... become blank in number and date columns",
        "numbers": "1,200,000 becomes 1200000 when only one reading is possible",
        "dates": "25/06/2026 becomes 2026-06-25 when only one reading is possible",
    },
    "correct": {
        "duplicates": "drop exact repeats of an earlier row",
        "excel": "undo Excel damage: 46188 back to a date, 412 back to 0412",
        "missing": "N/A, null, - ... become blank in text columns",
        "numbers": "1,200 (1200 or 1.2?), currency, percent and (500)",
        "dates": "03/04/2026 (day or month first?) and 2-digit years",
        "typos": "a rare spelling becomes the common one",
        "invalid": "blank out text in number columns and impossible dates",
        "outliers": "blank out numbers far outside the usual range",
        "fill": "fill cells that are already blank with the median or the most common value",
    },
}


# ----------------------------------------------------------- shared helpers
def choose_rules(command: str, only: Optional[str], skip: Optional[str]) -> List[str]:
    """Apply --only and --skip. Changing data is opt-in, so only `check` has a default."""
    valid = RULES_FOR[command]
    if only is None and command != "check":
        listing = "\n".join(f"  {rule:<11}{text}" for rule, text in DESCRIPTIONS[command].items())
        raise CsvFixError(f"choose rules with --only, for example --only {valid[0]},{valid[1]} "
                          f"or --only all\n{listing}")

    def names(text: str) -> Sequence[str]:
        chosen = [name.strip().lower() for name in text.split(",")]
        for name in chosen:
            if name != "all" and name not in valid:
                raise CsvFixError(f"{command} has no rule {name!r}; choose from {', '.join(valid)}")
        return valid if "all" in chosen else chosen

    wanted = set(names(only or "all")) - set(names(skip) if skip else ())
    return [rule for rule in valid if rule in wanted]


def show(value: str) -> str:
    """Quoted, shortened, and with control characters escaped, so it is safe to print."""
    return json.dumps(value if len(value) <= 40 else value[:37] + "...", ensure_ascii=False)


def count_rows(n: int) -> str:
    return f"{n} row" if n == 1 else f"{n} rows"


def list_lines(lines: List[int], limit: int) -> str:
    more = f" (+{len(lines) - limit} more)" if len(lines) > limit else ""
    return ("line " if len(lines) == 1 else "lines ") + ", ".join(map(str, lines[:limit])) + more


def print_summary(changed: Counter, skipped: Counter, table: Table, output: str) -> None:
    print("\nSummary (cells changed, or rows dropped for duplicates)")
    for rule in ALL_RULES:
        if rule in changed or rule in skipped:
            note = f"   ({skipped[rule]} skipped)" if skipped[rule] else ""
            print(f"  {rule:<11}{changed[rule]}{note}")
    if not changed and not skipped:
        print("  nothing to change")
    print(f"Wrote {output}: {count_rows(len(table.lines))}")


# ------------------------------------------------------------------- check
def render_report(table: Table, kinds: List[str], issues: List[Issue], max_rows: int) -> str:
    lines = [f"{count_rows(len(table.lines))}, {len(table.headers)} columns, {len(issues)} issues", ""]
    width = max([len(show(h)) for h in table.headers] + [6])
    per_column: Dict[str, Counter] = {}
    groups: Dict[Tuple[str, str, str], List[Issue]] = {}
    for issue in issues:
        per_column.setdefault(issue.column, Counter())[issue.rule] += 1
        groups.setdefault((issue.handled_by, issue.rule, issue.column), []).append(issue)
    for header, kind in zip(table.headers, kinds):
        counts = ", ".join(f"{rule} {n}" for rule, n in per_column.get(header, {}).items())
        lines.append(f"  {show(header):<{width}}  {kind:<8}{counts or '-'}")
    for command, title in (("sanitize", "SANITIZE can fix these safely (only one possible meaning)"),
                           ("correct", "CORRECT will ask you about these (judgement calls)"),
                           ("you", "CHECK these yourself (csvfix cannot repair them)")):
        chosen = [(key, found) for key, found in groups.items() if key[0] == command]
        if chosen:
            lines += ["", title]
        for (_, rule, column), found in chosen:
            where = list_lines([i.row for i in found], max_rows)
            lines.append(f"  [{rule}] {column}: {len(found)} found, {where}")
            lines.append(f"      e.g. {show(found[0].value) + ': ' if found[0].value else ''}{found[0].detail}")
    return "\n".join(lines)


def cmd_check(args: argparse.Namespace) -> int:
    rules = choose_rules("check", args.only, args.skip)
    if args.output:
        check_output(args.output, args.file, args.force)
    start = time.perf_counter()
    table = load_table(args.file)
    kinds = [column_kind(values) for values in table.columns]
    issues = check(table, rules, kinds, args.near)
    report = json.dumps({
        "rows": len(table.lines), "seconds": round(time.perf_counter() - start, 3),
        "columns": [{"column": h, "type": k} for h, k in zip(table.headers, kinds)],
        "issues": [issue.to_dict() for issue in issues]}, indent=2)
    if args.output:
        write_file(args.output, report.encode())
    print(report if args.format == "json" else render_report(table, kinds, issues, args.max_rows))
    return EXIT_ISSUES if args.strict and issues else EXIT_OK


# ---------------------------------------------------------------- sanitize
def run_sanitize(table: Table, rules: Sequence[str]) -> Counter:
    """Apply every safe change; returns how many cells each rule changed."""
    changed: Counter = Counter()
    for rule in rules:
        for proposal in find(table, rule):
            if proposal.command == "sanitize":
                apply(table, proposal)
                changed[rule] += len(proposal.cells)
    return changed


def cmd_sanitize(args: argparse.Namespace) -> int:
    rules = choose_rules("sanitize", args.only, args.skip)
    check_output(args.output, args.file, args.force)
    table = load_table(args.file)
    changed = run_sanitize(table, rules)
    save_table(table, args.output)
    print_summary(changed, Counter(), table, args.output)
    return EXIT_OK


# ----------------------------------------------------------------- correct
CHOICES = {  # answers offered for values with two possible meanings
    "numbers": {"t": "[t]housands", "d": "[d]ecimal"},
    "dates": {"d": "[d]ay first", "m": "[m]onth first"},
}


def describe(table: Table, p: Proposal, position: str) -> str:
    """The question text: what changes, where, and why."""
    column = "whole rows" if p.column is None else table.headers[p.column]
    lines = [f"\n[{position}] {p.rule} · {column} · {count_rows(len(p.cells))}"]
    where = list_lines([table.lines[row] for row in p.cells], 3)
    if p.column is None:
        lines.append(f"  drop {where}")
    else:
        samples = dict.fromkeys(
            f"{show(table.columns[p.column][row])} → {' or '.join(map(show, options.values()))}"
            for row, options in p.cells.items())
        lines += [f"  {sample}" for sample in list(samples)[:3]]
        lines.append(f"  {where}")
    return "\n".join(lines + [f"  why: {p.why}"])


def ask(p: Proposal) -> str:
    """Read one valid answer: an option letter, n (no), a (yes to all) or q (quit)."""
    if "y" in p.cells[next(iter(p.cells))]:
        prompt, valid = "  Apply? [y]es / [n]o / [a]ll in this column / [q]uit: ", "ynaq"
    else:
        options = CHOICES[p.rule]
        hint = f" (the rest of the column suggests {p.suggested})" if p.suggested else ""
        prompt = f"  {' / '.join(options.values())} / [n]either / [q]uit{hint}: "
        valid = "".join(options) + "nq"
    while True:
        answer = input(prompt).strip().lower()
        if len(answer) == 1 and answer in valid:
            return answer
        print(f"  Please answer with one of: {', '.join(valid)}")


def cmd_correct(args: argparse.Namespace) -> int:
    rules = choose_rules("correct", args.only, args.skip)
    if not args.yes and not sys.stdin.isatty():
        raise CsvFixError("correct asks questions, but there is no terminal to answer them; "
                          "use --yes to accept every suggestion")
    check_output(args.output, args.file, args.force)
    table = load_table(args.file)
    changed = run_sanitize(table, SANITIZE_RULES) if args.sanitize else Counter()
    skipped: Counter = Counter()
    for rule in rules:  # each rule sees the result of the ones before it
        proposals = [p for p in find(table, rule) if p.command == "correct"]
        yes_to_all = set()  # columns where the user answered "a"
        for number, p in enumerate(proposals, 1):
            if args.yes:
                answer = p.suggested or "n"
            elif p.column in yes_to_all and p.suggested == "y":
                answer = "y"
            else:
                print(describe(table, p, f"{number}/{len(proposals)}"))
                answer = ask(p)
            if answer == "q":
                print("Quit: nothing was written.")
                return EXIT_ERROR
            if answer == "a":
                yes_to_all.add(p.column)
                answer = "y"
            if answer == "n":
                skipped[rule] += len(p.cells)
            else:
                apply(table, p, answer)
                changed[rule] += len(p.cells)
    save_table(table, args.output)
    print_summary(changed, skipped, table, args.output)
    return EXIT_OK


# -------------------------------------------------------------------- main
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="csvfix", description="Fixes what is certain, asks about what is not.")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    commands = parser.add_subparsers(required=True, metavar="{check,sanitize,correct}")

    def command(name: str, func, text: str) -> argparse.ArgumentParser:
        p = commands.add_parser(name, help=text, description=text)
        p.set_defaults(func=func)
        p.add_argument("file", metavar="FILE", help="CSV file, or - for stdin")
        p.add_argument("-o", "--output", required=name != "check",
                       help="save the full report as JSON" if name == "check" else "where to write the new CSV")
        p.add_argument("--only", metavar="RULES", help=f"comma-separated: all, {', '.join(RULES_FOR[name])}")
        p.add_argument("--skip", metavar="RULES", help="rules to leave out")
        p.add_argument("--force", action="store_true", help="overwrite the output if it exists")
        return p

    p = command("check", cmd_check, "report problems; changes nothing")
    p.add_argument("--near", action="store_true", help="also report rows that differ only in case or spacing")
    p.add_argument("--max-rows", type=int, default=5, help="line numbers to list per problem (default 5)")
    p.add_argument("--format", choices=["text", "json"], default="text")
    p.add_argument("--strict", action="store_true", help="exit with code 1 if there are issues")
    command("sanitize", cmd_sanitize, "make only the changes that are certain")
    p = command("correct", cmd_correct, "propose judgement calls and ask about each one")
    p.add_argument("--sanitize", action="store_true", help="run every sanitize rule first")
    p.add_argument("--yes", action="store_true",
                   help="accept every suggestion; changes without one are skipped")
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except BrokenPipeError:  # e.g. `csvfix check x.csv | head`
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return EXIT_OK
    except (KeyboardInterrupt, EOFError):
        print("\ncsvfix: stopped, nothing was written", file=sys.stderr)
        return EXIT_ERROR
    except (OSError, CsvFixError) as exc:
        print(f"csvfix: error: {exc}", file=sys.stderr)
        return EXIT_ERROR


def run() -> None:
    sys.stdout.reconfigure(errors="backslashreplace")  # old Windows consoles cannot print ₹
    sys.exit(main())
