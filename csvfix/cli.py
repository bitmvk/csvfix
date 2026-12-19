"""Command line:  csvfix check | sanitize | correct   (see ``csvfix --help``)."""
from __future__ import annotations

import argparse
import csv
import json
import math
import os
import sys
import time
from collections import Counter
from dataclasses import replace
from typing import Dict, List, Optional, Set, Tuple

from . import __version__
from .record import Answers, load_answers, save_answers, save_log
from .rules import (ALL_RULES, COLUMN_RULES, CORRECT_RULES, ROW_RULES, SANITIZE_RULES, Column,
                    Issue, Proposal, Settings, analyse, apply, check, find, refresh)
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
def require_rules(command: str, only: List[str]) -> None:
    """Changing data is opt-in: explain the rules when none were chosen."""
    if not only:
        listing = "\n".join(f"  {rule:<11}{text}" for rule, text in DESCRIPTIONS[command].items())
        raise CsvFixError(f"choose rules with --only, for example --only {RULES_FOR[command][0]} "
                          f"or --only all\n{listing}")


def rule_names(command: str, text: str) -> Set[str]:
    valid = RULES_FOR[command]
    chosen = {name.strip().lower() for name in text.split(",")}
    unknown = chosen - set(valid) - {"all"}
    if unknown:
        raise CsvFixError(f"{command} has no rule {min(unknown)!r}; choose from {', '.join(valid)}")
    return set(valid) if "all" in chosen else chosen


def column_positions(table: Table, name: str) -> Set[int]:
    """Columns with this header. A repeated header can also be given as "name (column 2)"."""
    found = {col for col, header in enumerate(table.headers) if name in (header, table.label(col))}
    if not found:
        raise CsvFixError(f"no column named {name!r}; the file has {', '.join(table.headers)}")
    return found


def listed_columns(table: Table, text: str) -> Set[int]:
    names = next(csv.reader([text], skipinitialspace=True), [])   # a name with a comma can be quoted
    return set().union(*(column_positions(table, name) for name in names))


def split_options(table: Table, texts: List[str]) -> Tuple[List[str], Dict[int, List[str]]]:
    """Separate values for every column ("3") from those for one column ("salary=3")."""
    general: List[str] = []
    specific: Dict[int, List[str]] = {}
    for text in texts:
        name, equals, value = text.rpartition("=")
        if equals:
            for col in column_positions(table, name.strip()):
                specific.setdefault(col, []).append(value)
        else:
            general.append(text)
    return general, specific


def outlier_range(text: str) -> float:
    try:
        number = float(text)
    except ValueError:
        number = 0
    if not (math.isfinite(number) and number > 0):
        raise CsvFixError(f"--outlier-range must be a positive number, not {text!r}")
    return number


def build_settings(command: str, args: argparse.Namespace, table: Table) -> Tuple[Dict[int, Settings], frozenset]:
    """Turn the flags into settings for each column, plus the rules that judge whole rows.
    A value given for one column beats the general one; skipped rules and missing words add up."""
    def combine(texts: List[str]) -> Set[str]:
        return set().union(*(rule_names(command, text) for text in texts))

    chosen = listed_columns(table, args.columns) if args.columns else set(range(len(table.headers)))
    if args.skip_columns:
        chosen -= listed_columns(table, args.skip_columns)
    only, only_for = split_options(table, args.only or ["all"])     # only `check` may omit --only
    skip, skip_for = split_options(table, args.skip)
    words, words_for = split_options(table, args.missing)
    reach, reach_for = split_options(table, args.outlier_range)

    general_rules = combine(only) - combine(skip)
    settings = {}
    for col in sorted(chosen):
        rules = combine(only_for[col]) - combine(skip) if col in only_for else general_rules
        missing = ",".join(words + words_for.get(col, [])).split(",")
        settings[col] = Settings(
            rules=frozenset(rules - combine(skip_for.get(col, []))),
            missing=frozenset(word.strip().lower() for word in missing if word.strip()),
            outlier_range=outlier_range((reach_for.get(col) or reach or ["1.5"])[-1]))

    all_columns = len(chosen) == len(table.headers)
    row_rules = frozenset(general_rules & ROW_RULES) if all_columns else frozenset()
    if not row_rules and not any(s.rules & set(COLUMN_RULES) for s in settings.values()):
        raise CsvFixError("nothing to do: no chosen rule applies to the chosen columns "
                          "(duplicates always compares whole rows)")
    return settings, row_rules


def check_destinations(args: argparse.Namespace) -> None:
    """Refuse unsafe output paths before any work is done."""
    if args.dry_run:
        return                          # nothing will be written, whatever the other flags say
    if not args.output:
        raise CsvFixError("say where to write the new CSV with -o, or preview with --dry-run")
    paths = [args.output] + ([args.log] if args.log else [])
    old_answers, new_answers = getattr(args, "answers", None), getattr(args, "save_answers", None)
    if new_answers:
        paths.append(new_answers)
    if len({os.path.realpath(path) for path in paths}) < len(paths):
        raise CsvFixError("the output files must all be different")
    for path in paths:
        updating = path == new_answers and old_answers and os.path.realpath(path) == os.path.realpath(old_answers)
        check_output(path, args.file, args.force or bool(updating))
        if old_answers and not updating and os.path.realpath(path) == os.path.realpath(old_answers):
            raise CsvFixError(f"{path} holds your saved answers; write somewhere else")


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
def render_report(table: Table, columns: Dict[int, Column], issues: List[Issue], max_rows: int) -> str:
    lines = [f"{count_rows(len(table.lines))}, {len(table.headers)} columns, {len(issues)} issues", ""]
    width = max([len(show(table.label(col))) for col in columns] + [6])
    per_column: Dict[str, Counter] = {}
    groups: Dict[Tuple[str, str, str], List[Issue]] = {}
    for issue in issues:
        per_column.setdefault(issue.column, Counter())[issue.rule] += 1
        groups.setdefault((issue.handled_by, issue.rule, issue.column), []).append(issue)
    for col, c in columns.items():
        counts = ", ".join(f"{rule} {n}" for rule, n in per_column.get(table.label(col), {}).items())
        lines.append(f"  {show(table.label(col)):<{width}}  {c.kind:<8}{counts or '-'}")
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
    if args.output:
        check_output(args.output, args.file, args.force)
    start = time.perf_counter()
    table = load_table(args.file)
    settings, row_rules = build_settings("check", args, table)
    columns = analyse(table, settings)
    issues = check(table, columns, row_rules, args.near)
    if args.output or args.format == "json":
        report = json.dumps({
            "rows": len(table.lines), "seconds": round(time.perf_counter() - start, 3),
            "columns": [{"column": table.label(col), "type": c.kind} for col, c in columns.items()],
            "issues": [issue.to_dict() for issue in issues]}, indent=2)
        if args.output:
            write_file(args.output, report.encode())
    print(report if args.format == "json" else render_report(table, columns, issues, args.max_rows))
    return EXIT_ISSUES if args.strict and issues else EXIT_OK


# ---------------------------------------------------------------- sanitize
def run_sanitize(table: Table, settings: Dict[int, Settings], preview: bool = False) -> List[tuple]:
    """Apply every safe change, in memory. Returns the log entries."""
    log: List[tuple] = []
    columns = analyse(table, settings)
    for rule in SANITIZE_RULES:
        proposals = [p for p in find(table, rule, columns, frozenset()) if p.command == "sanitize"]
        for p in proposals:
            if preview:
                print(describe(table, p))
            log += apply(table, p)
        refresh(table, columns, proposals)
    return log


def count_by_rule(log: List[tuple]) -> Counter:
    return Counter(rule for _, _, _, rule, *_ in log)


def cmd_sanitize(args: argparse.Namespace) -> int:
    require_rules("sanitize", args.only)
    check_destinations(args)
    table = load_table(args.file)
    settings, _ = build_settings("sanitize", args, table)
    log = run_sanitize(table, settings, args.dry_run)
    if args.dry_run:
        print(f"\nDry run: {len(log)} changes found, nothing was written.")
        return EXIT_OK
    save_table(table, args.output)
    if args.log:
        save_log(args.log, log)
    print_summary(count_by_rule(log), Counter(), table, args.output)
    return EXIT_OK


# ----------------------------------------------------------------- correct
CHOICES = {  # answers offered for values with two possible meanings
    "numbers": {"t": "[t]housands", "d": "[d]ecimal"},
    "dates": {"d": "[d]ay first", "m": "[m]onth first"},
}


def describe(table: Table, p: Proposal, position: str = "") -> str:
    """The question text: what changes, where, and why."""
    column = "whole rows" if p.column is None else table.label(p.column)
    lines = [f"\n{position}{p.rule} · {column} · {count_rows(len(p.cells))}"]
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


def options_of(p: Proposal) -> Dict[str, str]:
    """Answer letters this proposal accepts, besides n and q."""
    return next(iter(p.cells.values()))


def ask(p: Proposal) -> str:
    """Read one valid answer: an option letter, n (no), a (yes to all) or q (quit)."""
    if "y" in options_of(p):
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
    require_rules("correct", args.only)
    interactive = sys.stdin.isatty()
    if not (interactive or args.yes or args.answers or args.dry_run):
        raise CsvFixError("correct asks questions, but there is no terminal to answer them; "
                          "use --answers FILE, or --yes to accept every suggestion")
    check_destinations(args)
    answers: Answers = load_answers(args.answers) if args.answers else {}
    table = load_table(args.file)
    settings, row_rules = build_settings("correct", args, table)
    log: List[tuple] = []
    if args.sanitize:
        safe = {col: replace(chosen, rules=frozenset(SANITIZE_RULES)) for col, chosen in settings.items()}
        log = run_sanitize(table, safe, args.dry_run)
    columns = analyse(table, settings)
    skipped: Counter = Counter()
    reused = previewed = 0
    for rule in CORRECT_RULES:          # each rule sees the result of the ones before it
        proposals = [p for p in find(table, rule, columns, row_rules) if p.command == "correct"]
        applied: List[Proposal] = []
        yes_to_all: Set[Optional[int]] = set()  # columns where the user answered "a"
        for number, p in enumerate(proposals, 1):
            question = (rule, "*" if p.column is None else table.label(p.column), p.change)
            text = describe(table, p, f"[{number}/{len(proposals)}] ")
            if args.dry_run:
                print(text)
                previewed += len(p.cells)
                continue
            answer = answers.get(question, "")
            if answer == "n" or answer in options_of(p):
                reused += 1
            elif args.yes:
                answer = p.suggested or "n"     # not saved: nobody decided this
            else:
                if p.column in yes_to_all and "y" in options_of(p):
                    answer = "y"
                elif interactive:
                    print(text)
                    answer = ask(p)
                else:
                    raise CsvFixError(f"a new question has no saved answer, so nothing was written:{text}")
                if answer == "q":
                    print("Quit: nothing was written.")
                    return EXIT_ERROR
                if answer == "a":
                    yes_to_all.add(p.column)
                    answer = "y"
                answers[question] = answer
            if answer == "n":
                skipped[rule] += len(p.cells)
            else:
                log += apply(table, p, answer)
                applied.append(p)
        refresh(table, columns, applied)
    if args.dry_run:
        print(f"\nDry run: {len(log) + previewed} changes found, nothing was written.")
        return EXIT_OK
    save_table(table, args.output)
    if args.log:
        save_log(args.log, log)
    if args.save_answers:
        save_answers(args.save_answers, answers)
    print_summary(count_by_rule(log), skipped, table, args.output)
    if args.answers:
        print(f"Reused {reused} saved answer{'' if reused == 1 else 's'}")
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
        p.add_argument("-o", "--output",
                       help="save the full report as JSON" if name == "check" else "where to write the new CSV")
        # These four can be repeated, and take COLUMN=VALUE to set one column.
        p.add_argument("--only", metavar="[COLUMN=]RULES", action="append", default=[],
                       help=f"comma-separated: all, {', '.join(RULES_FOR[name])}")
        p.add_argument("--skip", metavar="[COLUMN=]RULES", action="append", default=[], help="rules to leave out")
        p.add_argument("--missing", metavar="[COLUMN=]WORDS", action="append", default=[],
                       help="extra words that mean missing, e.g. TBD,999")
        p.add_argument("--outlier-range", metavar="[COLUMN=]N", action="append", default=[],
                       help="how far outside the middle half is an outlier (default 1.5; 3 = only extreme)")
        p.add_argument("--columns", metavar="NAMES", help="look only at these columns")
        p.add_argument("--skip-columns", metavar="NAMES", help="columns to leave alone")
        if name != "check":
            p.add_argument("--log", metavar="FILE", help="write every change to a CSV")
            p.add_argument("--dry-run", action="store_true", help="show the changes without writing anything")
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
    p.add_argument("--save-answers", metavar="FILE", help="save your answers to reuse on the next file")
    p.add_argument("--answers", metavar="FILE", help="reuse saved answers; only new questions are asked")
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
