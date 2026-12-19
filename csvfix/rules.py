"""The detection rules.

Each rule looks at the table and returns Proposals: "change these cells like this,
because ...". All three commands use the same proposals, so they can never disagree:
    check     lists them
    sanitize  applies those with command == "sanitize" (only one possible meaning)
    correct   asks about those with command == "correct" (a judgement call)
Proposals with command == "you" are only reported: the original data is gone.
"""
from __future__ import annotations

import re
import statistics
from collections import Counter
from dataclasses import asdict, dataclass
from decimal import Decimal
from typing import Dict, Iterable, List, Optional, Set

from .table import Table
from .values import (EXCEL_ROUNDED, excel_day, is_missing_token, number_value, parse_date,
                     parse_number)

TYPE_THRESHOLD = 0.80   # share of values that must parse for a column to be number/date
IQR_K = 1.5             # outlier fence: Q1 - K*IQR .. Q3 + K*IQR
MIN_OUTLIER_N = 8       # too few numbers -> quartiles are meaningless
TYPO_MIN_COUNT = 10     # the correct spelling must be used at least this often ...
TYPO_RATIO = 10         # ... and this many times more than the typo
TYPO_MIN_LENGTH = 5     # shorter words differ by one letter too easily (Pune / Puri)
SPACES = " \t\r\n\xa0"  # \xa0 is the non-breaking space copied from web pages
EXCEL_ROW_LIMITS = (65_536, 1_048_576)  # .xls and .xlsx; Excel drops every row after these
CODE_LENGTH = 8         # whole numbers all this long or longer are codes (phones, barcodes)

ID_NAME = re.compile(r"(^|[_\- ])(user|customer|order|employee|student|product)?id$"
                     r"|(zip|pin|postal)[_\- ]?(code)?$|phone|mobile", re.IGNORECASE)

Cells = Dict[int, Dict[str, str]]  # row position -> {answer letter: new text}


@dataclass
class Proposal:
    """One question for the user: the same kind of change to one or more cells."""
    rule: str
    command: str                # "sanitize", "correct" or "you"
    column: Optional[int]       # column position; None means whole rows
    cells: Cells
    why: str
    suggested: Optional[str] = "y"  # None when the data gives no hint


@dataclass(frozen=True)
class Issue:
    """One line of the `check` report."""
    rule: str
    handled_by: str
    column: str
    row: int                    # line number in the CSV file
    value: str
    detail: str

    def to_dict(self) -> dict:
        return asdict(self)


# ----------------------------------------------------------- column helpers
def column_kind(values: List[str]) -> str:
    """number / date / text / empty, decided by an 80% vote of the non-missing values."""
    present = [v.strip() for v in values if v.strip() and not is_missing_token(v)]
    if not present:
        return "empty"
    for kind, parse in (("number", parse_number), ("date", parse_date)):
        readable = sum(parse(v).kind != "invalid" for v in present)
        if readable / len(present) >= TYPE_THRESHOLD:
            return kind
    return "text"


def is_id_column(name: str, values: List[str]) -> bool:
    """IDs look like numbers, but a median or an outlier of an ID means nothing."""
    if ID_NAME.search(name) or re.search(r"[a-z](Id|ID)$", name):
        return True
    present = [v.strip() for v in values if v.strip() and not is_missing_token(v)]
    if any(re.fullmatch(r"0\d+", v) for v in present):      # 007
        return True
    present = [v for v in present if not EXCEL_ROUNDED.fullmatch(v)]
    if len(present) < 3 or not all(re.fullmatch(r"\d{1,18}", v) for v in present):
        return False
    if len(present[0]) >= CODE_LENGTH and len({len(v) for v in present}) == 1:
        return True
    numbers = [int(v) for v in present]
    return all(b == a + 1 for a, b in zip(numbers, numbers[1:]))


def _by_value(rule: str, command: str, col: int, values: List[str], rows: Iterable[int],
              new: Dict[str, str], why: Dict[str, str]) -> List[Proposal]:
    """One proposal per distinct old value, so equal cells are a single question."""
    groups: Dict[str, Cells] = {}
    for row in rows:
        old = values[row]
        groups.setdefault(old, {})[row] = {"y": new.get(old, "")}
    return [Proposal(rule, command, col, cells, why[old]) for old, cells in groups.items()]


# ------------------------------------------------------------------- rules
def find_spaces(table: Table, col: int, kind: str) -> List[Proposal]:
    # Not plain strip(): it also removes control characters, which in a Windows file are letters.
    cells = {row: {"y": v.strip(SPACES)} for row, v in enumerate(table.columns[col])
             if v != v.strip(SPACES)}
    return [Proposal("spaces", "sanitize", col, cells, "spaces around the value")] if cells else []


def find_missing(table: Table, col: int, kind: str) -> List[Proposal]:
    """N/A in a number column can only mean missing; in text it may be real (NA = Namibia)."""
    values = table.columns[col]
    rows = [row for row, v in enumerate(values) if is_missing_token(v)]
    command = "sanitize" if kind in ("number", "date") else "correct"
    reason = (f"can only mean missing in a {kind} column" if command == "sanitize"
              else "usually means missing, but could be a real word here")
    why = {values[row]: reason for row in rows}
    return _by_value("missing", command, col, values, rows, {}, why)


def find_formats(table: Table, col: int, kind: str) -> List[Proposal]:
    """Rules `numbers` and `dates`: readable values that are not in standard form."""
    rule, parse = ("numbers", parse_number) if kind == "number" else ("dates", parse_date)
    groups: Dict[tuple, Cells] = {}
    evidence: Set[str] = set()
    for row, value in enumerate(table.columns[col]):
        text = value.strip()
        reading = parse(text)
        if reading.evidence:
            evidence.add(reading.evidence)
        if reading.options:
            new = {key: value.replace(text, after, 1) for key, after in reading.options.items()}
            groups.setdefault((reading.kind, reading.why), {})[row] = new
    # Other values in the column may show which convention it uses, but only as a hint.
    hint = evidence.pop() if len(evidence) == 1 else None
    return [Proposal(rule, "sanitize" if group == "clear" else "correct", col, cells, why,
                     hint if group == "choice" else "y")
            for (group, why), cells in groups.items()]


def find_invalid(table: Table, col: int, kind: str) -> List[Proposal]:
    parse = parse_number if kind == "number" else parse_date
    values = table.columns[col]
    if is_id_column(table.headers[col], values):
        return []                       # A117 among numeric IDs is still an ID
    rows = [row for row, v in enumerate(values)
            if v.strip() and not is_missing_token(v) and parse(v.strip()).kind == "invalid"
            and not (kind == "date" and excel_day(v.strip()))]    # the excel rule handles those
    why = {values[row]: f"not a valid {kind}, but the rest of the column is" for row in rows}
    return _by_value("invalid", "correct", col, values, rows, {}, why)


def find_excel(table: Table, col: int, kind: str) -> List[Proposal]:
    """Damage left by opening and saving the file in Excel."""
    values = [v.strip() for v in table.columns[col]]
    if kind == "date":
        cells = {row: {"y": day} for row, v in enumerate(values) if (day := excel_day(v))}
        return [Proposal("excel", "correct", col, cells, "Excel turned this date into a day number")] if cells else []

    found = []
    rounded = {row: {} for row, v in enumerate(values) if EXCEL_ROUNDED.fullmatch(v)}
    if rounded and is_id_column(table.headers[col], values):
        found.append(Proposal("excel", "you", col, rounded, "Excel rounded a long number and its "
                              "last digits are lost; get them from the original file"))
    widths = Counter(len(v) for v in values if v.isdigit())
    if widths and any(v.startswith("0") and len(v) > 1 for v in values):
        width, count = widths.most_common(1)[0]
        short = {row: {"y": v.zfill(width)} for row, v in enumerate(values) if v.isdigit() and len(v) < width}
        if short and count >= TYPE_THRESHOLD * sum(widths.values()):
            found.append(Proposal("excel", "correct", col, short,
                                  f"Excel drops leading zeros; the other codes have {width} digits"))
    return found


def find_excel_row_limit(table: Table) -> List[Proposal]:
    """In 2020 England lost 15,841 COVID results to the 65,536-row limit, with no warning."""
    total = len(table.lines) + 1        # the header is a row too
    if total not in EXCEL_ROW_LIMITS:
        return []
    return [Proposal("excel", "you", None, {total - 2: {}},
                     f"the file stops at exactly {total:,} rows, Excel's limit; later rows may be missing")]


def one_edit_apart(a: str, b: str) -> bool:
    """One letter added, removed, replaced, or two neighbours swapped."""
    while a and b and a[0] == b[0]:
        a, b = a[1:], b[1:]
    while a and b and a[-1] == b[-1]:
        a, b = a[:-1], b[:-1]
    return (len(a) <= 1 and len(b) <= 1) or (len(a) == 2 and a == b[::-1])


def _spellings(word: str) -> Set[str]:
    """The word and every version with one letter removed. Two words one edit apart always
    share one of these, so a lookup replaces comparing every pair of words."""
    word = word.casefold()
    return {word} | {word[:i] + word[i + 1:] for i in range(len(word))}


def find_typos(table: Table, col: int, kind: str) -> List[Proposal]:
    values = table.columns[col]
    words = [v.strip() for v in values]     # spaces are a separate rule, not a typo
    counts = Counter(w for w in words if w and not is_missing_token(w) and not re.search(r"\d", w))
    index: Dict[str, Set[str]] = {}
    for word, count in counts.items():
        if count >= TYPO_MIN_COUNT:
            for spelling in _spellings(word):
                index.setdefault(spelling, set()).add(word)
    fixes: Dict[str, tuple] = {}            # rare spelling -> (common spelling, reason)
    for rare, count in counts.items():
        if not index or count * TYPO_RATIO > len(values):
            continue
        likely = []
        for common in set().union(*(index.get(s, ()) for s in _spellings(rare))):
            same_letters = common.casefold() == rare.casefold()
            close = min(len(rare), len(common)) >= TYPO_MIN_LENGTH and one_edit_apart(rare, common)
            if common != rare and counts[common] >= TYPO_RATIO * count and (same_letters or close):
                likely.append((common, "differs only in upper/lower case" if same_letters
                               else "1 letter differs"))
        if len(likely) == 1:  # two candidates would be a coin toss
            common, reason = likely[0]
            fixes[rare] = common, f"{reason} from a value used {counts[common]} times"
    rows = [row for row, word in enumerate(words) if word in fixes]
    new = {values[row]: values[row].replace(words[row], fixes[words[row]][0], 1) for row in rows}
    why = {values[row]: fixes[words[row]][1] for row in rows}
    return _by_value("typos", "correct", col, values, rows, new, why)


def find_outliers(table: Table, col: int, kind: str) -> List[Proposal]:
    values = table.columns[col]
    if is_id_column(table.headers[col], values):
        return []
    numbers = {}
    for row, value in enumerate(values):
        plain = number_value(value.strip())
        if plain is not None:
            numbers[row] = float(plain)
    if len(numbers) < MIN_OUTLIER_N:
        return []
    q1, _, q3 = statistics.quantiles(numbers.values(), n=4, method="inclusive")
    low, high = q1 - IQR_K * (q3 - q1), q3 + IQR_K * (q3 - q1)
    if not q3 > q1:
        return []
    rows = [row for row, x in numbers.items() if x < low or x > high]
    why = {values[row]: f"outside the usual range {low:.4g} to {high:.4g}" for row in rows}
    return _by_value("outliers", "correct", col, values, rows, {}, why)


def find_fill(table: Table, col: int, kind: str) -> List[Proposal]:
    values = table.columns[col]
    blanks = [row for row, v in enumerate(values) if not v.strip()]
    if not blanks or kind == "empty" or is_id_column(table.headers[col], values):
        return []
    if kind == "number":
        plain = [number_value(v.strip()) for v in values]
        numbers = [Decimal(v) for v in plain if v is not None]
        if not numbers:
            return []
        whole = all(n == n.to_integral_value() for n in numbers)
        # median_low picks a value that exists, so whole-number columns stay whole.
        median = statistics.median_low(numbers) if whole else statistics.median(numbers)
        fill, why = format(median, "f"), f"median of {len(numbers)} numbers"
    else:
        known = Counter(v for v in values if v.strip() and not is_missing_token(v)
                        and (kind == "text" or parse_date(v.strip()).kind != "invalid"))
        if not known or known.most_common(1)[0][1] < 2:
            return []  # nothing repeats, so there is no "most common" value
        fill, count = known.most_common(1)[0]
        why = f"most common value, used {count} times"
    return [Proposal("fill", "correct", col, {row: {"y": fill} for row in blanks}, why)]


def find_duplicates(table: Table) -> List[Proposal]:
    seen: Set[tuple] = set()
    cells: Cells = {}
    for row, record in enumerate(table.rows()):
        if record in seen:
            cells[row] = {"y": ""}
        seen.add(record)
    return [Proposal("duplicates", "correct", None, cells, "exact copy of an earlier row")] if cells else []


# rule -> (finder, column kinds it applies to)
COLUMN_RULES = {
    "spaces": (find_spaces, ("number", "date", "text", "empty")),
    "excel": (find_excel, ("number", "date")),
    "missing": (find_missing, ("number", "date", "text", "empty")),
    "numbers": (find_formats, ("number",)),
    "dates": (find_formats, ("date",)),
    "typos": (find_typos, ("text",)),
    "invalid": (find_invalid, ("number", "date")),
    "outliers": (find_outliers, ("number",)),
    "fill": (find_fill, ("number", "date", "text")),
}
# Order matters in `correct`. Duplicates are judged before any cell changes. Fill comes before
# the rules that blank cells, so a value we remove is never replaced by one we made up.
SANITIZE_RULES = ("spaces", "missing", "numbers", "dates")
CORRECT_RULES = ("duplicates", "fill", "excel", "missing", "numbers", "dates", "typos", "invalid",
                 "outliers")
ALL_RULES = ("spaces",) + CORRECT_RULES


# ---------------------------------------------------- used by the commands
def find(table: Table, rule: str, kinds: Optional[List[str]] = None) -> List[Proposal]:
    """Every proposal one rule makes for the table as it is now."""
    if rule == "duplicates":
        return find_duplicates(table)
    finder, applies_to = COLUMN_RULES[rule]
    kinds = kinds or [column_kind(values) for values in table.columns]
    whole_file = find_excel_row_limit(table) if rule == "excel" else []
    return whole_file + [p for col, kind in enumerate(kinds) if kind in applies_to
                         for p in finder(table, col, kind)]


def apply(table: Table, proposal: Proposal, answer: str = "y") -> None:
    """Carry out a proposal using one of its answer letters."""
    if proposal.column is None:
        table.drop_rows(set(proposal.cells))
        return
    values = table.columns[proposal.column]
    for row, options in proposal.cells.items():
        values[row] = options[answer]


def check(table: Table, rules: Iterable[str], kinds: List[str], near: bool = False) -> List[Issue]:
    """Turn the proposals into a flat list of issues, one per affected cell."""
    rules = set(rules)
    issues: List[Issue] = []

    def add(rule: str, command: str, col: Optional[int], row: int, detail: str) -> None:
        issues.append(Issue(rule, command, "*" if col is None else table.headers[col], table.lines[row],
                            "" if col is None else table.columns[col][row], detail))

    for rule in ALL_RULES:
        if rule not in rules or rule == "fill":
            continue
        for p in find(table, rule, kinds):
            for row, options in p.cells.items():
                new = " or ".join(options.values())
                add(rule, p.command, p.column, row, p.why + (f"; could be {new}" if new else ""))
    if rules & {"missing", "fill"}:  # blanks are missing values that `correct --only fill` can fill
        for col, values in enumerate(table.columns):
            for row, value in enumerate(values):
                if not value.strip():
                    add("missing", "correct", col, row, "blank")
    if near and "duplicates" in rules:
        issues += _near_duplicates(table)
    return issues


def _near_duplicates(table: Table) -> List[Issue]:
    """Rows equal to an earlier one except for case and spacing (reported, never changed)."""
    exact, loose, issues = set(), set(), []
    for row, record in enumerate(table.rows()):
        key = tuple(" ".join(v.lower().split()) for v in record)
        if key in loose and record not in exact:
            issues.append(Issue("duplicates", "you", "*", table.lines[row], "",
                                "near duplicate: same as an earlier row except case or spacing"))
        exact.add(record)
        loose.add(key)
    return issues
