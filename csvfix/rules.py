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
from typing import Callable, Dict, FrozenSet, Iterable, List, Optional, Set

from .table import Table
from .values import EXCEL_ROUNDED, MISSING_TOKENS, Reading, excel_day, parse_date, parse_number

TYPE_THRESHOLD = 0.80   # share of values that must parse for a column to be number/date
MIN_OUTLIER_N = 8       # too few numbers -> quartiles are meaningless
TYPO_MIN_COUNT = 10     # the correct spelling must be used at least this often ...
TYPO_RATIO = 10         # ... and this many times more than the typo
TYPO_MIN_LENGTH = 5     # shorter words differ by one letter too easily (Pune / Puri)
SPACES = " \t\r\n\xa0"  # \xa0 is the non-breaking space copied from web pages
EXCEL_ROW_LIMITS = (65_536, 1_048_576)  # .xls and .xlsx; Excel drops every row after these
CODE_LENGTH = 8         # whole numbers all this long or longer are codes (phones, barcodes)

ID_NAME = re.compile(r"(^|[_\- ])(user|customer|order|employee|student|product)?id$"
                     r"|(zip|pin|postal)[_\- ]?(code)?$|phone|mobile", re.IGNORECASE)
LEADING_ZERO, WHOLE, DIGIT = re.compile(r"0\d+"), re.compile(r"\d{1,18}"), re.compile(r"\d")

Cells = Dict[int, Dict[str, str]]  # row position -> {answer letter: new text}


@dataclass(frozen=True)
class Settings:
    """What the user chose for one column."""
    rules: FrozenSet[str] = frozenset()         # the rules switched on
    missing: FrozenSet[str] = frozenset()       # extra words that mean missing, in lower case
    outlier_range: float = 1.5                  # usual range: Q1 - N*IQR .. Q3 + N*IQR


@dataclass
class Proposal:
    """One question for the user: the same kind of change to one or more cells."""
    rule: str
    command: str                # "sanitize", "correct" or "you"
    column: Optional[int]       # column position; None means whole rows
    cells: Cells
    why: str
    change: str                 # names the question, so a saved answer can be matched to it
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


# ------------------------------------------------------------ column facts
class Column:
    """One column plus the facts every rule needs, worked out once.

    Works on distinct values: 100,000 rows often hold only a few hundred of them."""

    def __init__(self, name: str, values: List[str], settings: Settings) -> None:
        self.name, self.values, self.settings = name, values, settings
        self.texts = [v.strip() for v in values]
        counts = Counter(self.texts)
        self.missing = {t for t in counts if t.lower() in MISSING_TOKENS or t.lower() in settings.missing}
        self.present = {t: n for t, n in counts.items() if t and t not in self.missing}
        self.kind, self.readings = self._vote()
        self.is_id = self._is_id()

    def _vote(self) -> tuple:
        """number / date / text / empty: 80% of the non-missing values must be readable."""
        if not self.present:
            return "empty", {}
        for kind, parse in (("number", parse_number), ("date", parse_date)):
            readings = self._read(parse)
            if readings:
                return kind, readings
        return "text", {}

    def _read(self, parse: Callable[[str], Reading]) -> Optional[Dict[str, Reading]]:
        """Every value's meaning, or None as soon as too many are unreadable."""
        total, invalid, readings = sum(self.present.values()), 0, {}
        for text, count in self.present.items():
            readings[text] = parse(text)
            if readings[text].kind == "invalid":
                invalid += count
                if (total - invalid) / total < TYPE_THRESHOLD:
                    return None
        return readings

    def _is_id(self) -> bool:
        """IDs look like numbers, but a median or an outlier of an ID means nothing."""
        if ID_NAME.search(self.name) or re.search(r"[a-z](Id|ID)$", self.name):
            return True
        if self.kind != "number":
            return False
        if any(LEADING_ZERO.fullmatch(v) for v in self.present):     # 007
            return True
        codes = [v for v in self.present if not EXCEL_ROUNDED.fullmatch(v)]
        if len(codes) < 3:
            return False
        if len(codes[0]) >= CODE_LENGTH and len({len(v) for v in codes}) == 1 and all(map(str.isalnum, codes)):
            return True                 # letters are fine here: 2024010486939, 202417H100324
        if not all(WHOLE.fullmatch(v) for v in codes):
            return False
        total = sum(self.present.values())
        numbers = [int(v) for v in codes]       # 1, 2, 3 ... and hardly any repeats
        return total - len(codes) <= total * 0.05 and all(b == a + 1 for a, b in zip(numbers, numbers[1:]))

    def rows_with(self, texts: Iterable[str]) -> List[int]:
        """Rows whose value is one of these."""
        wanted = set(texts)
        return [row for row, t in enumerate(self.texts) if t in wanted] if wanted else []

    def plain_numbers(self) -> Dict[str, str]:
        """text -> plain form, leaving out invalid values and those with two meanings."""
        plain = {t: t if r.kind == "plain" else r.options.get("y") for t, r in self.readings.items()}
        return {t: p for t, p in plain.items() if p is not None}


def analyse(table: Table, settings: Dict[int, Settings]) -> Dict[int, Column]:
    """Facts about each column that has settings, by position."""
    return {col: Column(table.headers[col], table.columns[col], chosen) for col, chosen in settings.items()}


def _by_value(rule: str, command: str, col: int, c: Column, why: Dict[str, str],
              new: Optional[Dict[str, str]] = None) -> List[Proposal]:
    """One proposal per distinct value in `why`, so equal cells are a single question.
    The new value comes from `new`, or is blank."""
    groups: Dict[str, Cells] = {}
    for row in c.rows_with(why):
        text, old = c.texts[row], c.values[row]
        after = old.replace(text, new[text], 1) if new else ""
        groups.setdefault(text, {})[row] = {"y": after}
    return [Proposal(rule, command, col, cells, why[text], f"{text} → {new[text] if new else 'blank'}")
            for text, cells in groups.items()]


# ------------------------------------------------------------------- rules
def find_spaces(col: int, c: Column) -> List[Proposal]:
    # Not plain strip(): it also removes control characters, which in a Windows file are letters.
    cells = {row: {"y": v.strip(SPACES)} for row, (v, t) in enumerate(zip(c.values, c.texts))
             if v != t and v != v.strip(SPACES)}
    return [Proposal("spaces", "sanitize", col, cells, "spaces around the value", "trim")] if cells else []


def find_missing(col: int, c: Column) -> List[Proposal]:
    """N/A in a number column can only mean missing; in text it may be real (NA = Namibia)."""
    listed = {t for t in c.missing if t.lower() in c.settings.missing}
    found = _by_value("missing", "sanitize", col, c, dict.fromkeys(listed, "you listed it with --missing"))
    if c.kind in ("number", "date"):
        command, reason = "sanitize", f"can only mean missing in a {c.kind} column"
    else:
        command, reason = "correct", "usually means missing, but could be a real word here"
    return found + _by_value("missing", command, col, c, dict.fromkeys(c.missing - listed, reason))


def find_formats(col: int, c: Column) -> List[Proposal]:
    """Rules `numbers` and `dates`: readable values that are not in standard form."""
    groups: Dict[tuple, Cells] = {}
    for row in c.rows_with(t for t, r in c.readings.items() if r.options):
        text, reading = c.texts[row], c.readings[c.texts[row]]
        groups.setdefault((reading.kind, reading.why), {})[row] = {
            key: c.values[row].replace(text, after, 1) for key, after in reading.options.items()}
    # Other values in the column may show which convention it uses, but only as a hint.
    evidence = {r.evidence for r in c.readings.values() if r.evidence}
    hint = evidence.pop() if len(evidence) == 1 else None
    rule = "numbers" if c.kind == "number" else "dates"
    return [Proposal(rule, "sanitize" if kind == "clear" else "correct", col, cells, why, why,
                     hint if kind == "choice" else "y")
            for (kind, why), cells in groups.items()]


def find_invalid(col: int, c: Column) -> List[Proposal]:
    if c.is_id:
        return []                       # A117 among numeric IDs is still an ID
    unreadable = [t for t, r in c.readings.items() if r.kind == "invalid"
                  and not (c.kind == "date" and excel_day(t))]  # the excel rule handles those
    reason = f"not a valid {c.kind}, but the rest of the column is"
    return _by_value("invalid", "correct", col, c, dict.fromkeys(unreadable, reason))


def find_excel(col: int, c: Column) -> List[Proposal]:
    """Damage left by opening and saving the file in Excel."""
    found = []
    if c.kind == "date":
        days = {t: excel_day(t) for t in c.present if excel_day(t)}
        cells = {row: {"y": days[c.texts[row]]} for row in c.rows_with(days)}
        if cells:
            found.append(Proposal("excel", "correct", col, cells, "Excel turned this date into a day number",
                                  "day number to date"))
        return found

    rounded = {row: {} for row in c.rows_with(t for t in c.present if EXCEL_ROUNDED.fullmatch(t))}
    if rounded and c.is_id:
        found.append(Proposal("excel", "you", col, rounded, "Excel rounded a long number and its "
                              "last digits are lost; get them from the original file", "rounded"))
    if any(LEADING_ZERO.fullmatch(t) for t in c.present):
        widths: Counter = Counter()
        for text, count in c.present.items():
            if text.isdigit():
                widths[len(text)] += count
        width, count = widths.most_common(1)[0]
        short = c.rows_with(t for t in c.present if t.isdigit() and len(t) < width)
        if short and count >= TYPE_THRESHOLD * sum(widths.values()):
            cells = {row: {"y": c.texts[row].zfill(width)} for row in short}
            found.append(Proposal("excel", "correct", col, cells, "Excel drops leading zeros; "
                                  f"the other codes have {width} digits", f"pad to {width} digits"))
    return found


def find_excel_row_limit(table: Table) -> List[Proposal]:
    """In 2020 England lost 15,841 COVID results to the 65,536-row limit, with no warning."""
    total = len(table.lines) + 1        # the header is a row too
    if total not in EXCEL_ROW_LIMITS:
        return []
    return [Proposal("excel", "you", None, {total - 2: {}}, f"the file stops at exactly {total:,} rows, "
                     "Excel's limit; later rows may be missing", "row limit")]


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


def find_typos(col: int, c: Column) -> List[Proposal]:
    counts = {t: n for t, n in c.present.items() if not DIGIT.search(t)}
    index: Dict[str, Set[str]] = {}
    for word, count in counts.items():
        if count >= TYPO_MIN_COUNT:
            for spelling in _spellings(word):
                index.setdefault(spelling, set()).add(word)
    if not index:
        return []
    new, why = {}, {}
    for rare, count in counts.items():
        if count * TYPO_RATIO > len(c.values):
            continue
        likely = []
        for common in set().union(*(index.get(s, ()) for s in _spellings(rare))):
            same_letters = common.casefold() == rare.casefold()
            close = min(len(rare), len(common)) >= TYPO_MIN_LENGTH and one_edit_apart(rare, common)
            if common != rare and counts[common] >= TYPO_RATIO * count and (same_letters or close):
                likely.append((common, "differs only in upper/lower case" if same_letters
                               else "1 letter differs"))
        if len(likely) == 1:            # two candidates would be a coin toss
            new[rare], reason = likely[0]
            why[rare] = f"{reason} from a value used {counts[new[rare]]} times"
    return _by_value("typos", "correct", col, c, why, new)


def find_outliers(col: int, c: Column) -> List[Proposal]:
    if c.is_id:
        return []
    value = {t: float(plain) for t, plain in c.plain_numbers().items()}
    numbers = [value[t] for t in c.texts if t in value]
    if len(numbers) < MIN_OUTLIER_N:
        return []
    q1, _, q3 = statistics.quantiles(numbers, n=4, method="inclusive")
    if not q3 > q1:
        return []
    reach = c.settings.outlier_range * (q3 - q1)
    low, high = q1 - reach, q3 + reach
    reason = f"outside the usual range {low:.4g} to {high:.4g}"
    return _by_value("outliers", "correct", col, c, {t: reason for t, x in value.items() if not low <= x <= high})


def find_fill(col: int, c: Column) -> List[Proposal]:
    blanks = [row for row, t in enumerate(c.texts) if not t]
    if not blanks or c.is_id:
        return []
    if c.kind == "number":
        plain = c.plain_numbers()
        numbers = [Decimal(plain[t]) for t in c.texts if t in plain]
        if not numbers:
            return []
        whole = all(n == n.to_integral_value() for n in numbers)
        # median_low picks a value that exists, so whole-number columns stay whole.
        median = statistics.median_low(numbers) if whole else statistics.median(numbers)
        fill, why = format(median, "f"), f"median of {len(numbers)} numbers"
    else:
        known = {t: n for t, n in c.present.items()
                 if c.kind == "text" or c.readings[t].kind != "invalid"}
        fill = max(known, key=known.get, default="")
        if known.get(fill, 0) < 2:
            return []                   # nothing repeats, so there is no "most common" value
        why = f"most common value, used {known[fill]} times"
    return [Proposal("fill", "correct", col, {row: {"y": fill} for row in blanks}, why, "fill blanks")]


def find_duplicates(table: Table) -> List[Proposal]:
    seen: Set[tuple] = set()
    cells: Cells = {}
    for row, record in enumerate(table.rows()):
        if record in seen:
            cells[row] = {"y": ""}
        seen.add(record)
    return [Proposal("duplicates", "correct", None, cells, "exact copy of an earlier row",
                     "drop repeats")] if cells else []


# rule -> (finder, column kinds it applies to)
COLUMN_RULES: Dict[str, tuple] = {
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


ROW_RULES = frozenset({"duplicates", "excel"})      # these also judge whole rows


# ---------------------------------------------------- used by the commands
def find(table: Table, rule: str, columns: Dict[int, Column], row_rules: FrozenSet[str]) -> List[Proposal]:
    """Every proposal one rule makes, for the columns that have it switched on.
    `columns` must describe the table as it is now; `row_rules` are those that judge whole rows."""
    found: List[Proposal] = []
    if rule in row_rules:
        found += find_duplicates(table) if rule == "duplicates" else find_excel_row_limit(table)
    if rule in COLUMN_RULES:
        finder, applies_to = COLUMN_RULES[rule]
        for col, c in columns.items():
            if rule in c.settings.rules and c.kind in applies_to:
                found += finder(col, c)
    return found


def apply(table: Table, p: Proposal, answer: str = "y") -> List[tuple]:
    """Carry out a proposal using one of its answer letters. Returns a log entry per change."""
    if p.column is None:
        records = list(table.rows())
        log = [(table.lines[row], "*", p.command, p.rule, table.delimiter.join(records[row]),
                "(row dropped)", p.why) for row in p.cells]
        table.drop_rows(set(p.cells))
        return log
    values, log = table.columns[p.column], []
    for row, options in p.cells.items():
        log.append((table.lines[row], table.label(p.column), p.command, p.rule, values[row],
                    options[answer], p.why))
        values[row] = options[answer]
    return log


def refresh(table: Table, columns: Dict[int, Column], changed: List[Proposal]) -> None:
    """Bring the column facts up to date after applying proposals."""
    rows_dropped = any(p.column is None for p in changed)
    for col in list(columns) if rows_dropped else {p.column for p in changed}:
        columns[col] = Column(table.headers[col], table.columns[col], columns[col].settings)


def check(table: Table, columns: Dict[int, Column], row_rules: FrozenSet[str],
          near: bool = False) -> List[Issue]:
    """Turn the proposals into a flat list of issues, one per affected cell."""
    issues: List[Issue] = []
    for rule in ALL_RULES:
        if rule == "fill":              # blanks are reported below, as missing
            continue
        for p in find(table, rule, columns, row_rules):
            label = "*" if p.column is None else table.label(p.column)
            for row, options in p.cells.items():
                new = " or ".join(options.values())
                issues.append(Issue(rule, p.command, label, table.lines[row],
                                    "" if p.column is None else table.columns[p.column][row],
                                    p.why + (f"; could be {new}" if new else "")))
    for col, c in columns.items():
        if c.settings.rules & {"missing", "fill"}:
            issues += [Issue("missing", "correct", table.label(col), table.lines[row], c.values[row], "blank")
                       for row, t in enumerate(c.texts) if not t]
    if near and "duplicates" in row_rules:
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
