"""What can one piece of text mean?  Reads a single number or date.

Every value gets a Reading with one of five kinds:
    plain    already in standard form, leave it alone
    clear    exactly one possible meaning, written unusually   -> `sanitize`
    guess    one likely meaning, but rewriting assumes or loses something -> `correct`
    choice   two possible meanings, a person has to pick       -> `correct`
    invalid  not a number / date at all                        -> `correct`
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Dict, Optional

MISSING_TOKENS = frozenset({"na", "n/a", "nan", "null", "none", "-", "--", "?"})
CENTURY_PIVOT = 69      # 2-digit years: 69-99 -> 19xx, 00-68 -> 20xx (same as Python)


@dataclass(frozen=True)
class Reading:
    kind: str
    options: Dict[str, str] = field(default_factory=dict)  # answer letter -> new text
    why: str = ""
    evidence: str = ""  # the convention this value proves: t/d for commas, d/m for dates


INVALID = Reading("invalid")


# ----------------------------------------------------------------- numbers
def _re(pattern: str) -> "re.Pattern[str]":
    return re.compile(pattern, re.ASCII)


DIGIT = _re(r"\d")
PLAIN = _re(r"[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?")
ONE_COMMA = _re(r"[+-]?[1-9]\d{0,2},\d{3}")                               # 1,200
GROUPED = _re(r"[+-]?[1-9](\d{0,2}(,\d{3})+|\d?(,\d{2})+,\d{3})(\.\d+)?")   # 1,200,000  12,34,567
DECIMAL_COMMA = _re(r"[+-]?\d+,\d+")                                      # 12,5
EURO_GROUPED = _re(r"[+-]?[1-9]\d{0,2}((\.\d{3})+,\d+|(\.\d{3}){2,})")      # 1.234,56
BRACKETS = re.compile(r"\((.+)\)")
CURRENCY = re.compile(r"([+-]?)\s*([₹$€£])\s*(.+)|([^₹$€£]+?)\s*([₹$€£])")


def parse_number(text: str) -> Reading:
    if not DIGIT.search(text):
        return INVALID
    if PLAIN.fullmatch(text):
        return Reading("plain")
    if ONE_COMMA.fullmatch(text):
        return Reading("choice", {"t": text.replace(",", ""), "d": text.replace(",", ".")},
                       "the comma may mark thousands or decimals")
    if GROUPED.fullmatch(text):
        return Reading("clear", {"y": text.replace(",", "")}, "thousands separators", "t")
    if DECIMAL_COMMA.fullmatch(text):
        return Reading("clear", {"y": text.replace(",", ".")}, "decimal comma", "d")
    if EURO_GROUPED.fullmatch(text):
        return Reading("clear", {"y": text.replace(".", "").replace(",", ".")},
                       "thousands separators", "d")

    # Currency, percent and (500): read what is inside, then pass on its meaning.
    if len(text) > 50:
        return INVALID
    if match := BRACKETS.fullmatch(text):
        inner, sign, why = match[1].strip(), "-", "brackets mean a negative amount"
    elif match := CURRENCY.fullmatch(text):
        inner, sign = (match[1] or "") + (match[3] or match[4]), ""
        why = f"removes the {match[2] or match[5]} symbol"
    elif text.endswith("%"):
        inner, sign, why = text[:-1].rstrip(), "", "removes the percent sign"
    else:
        return INVALID
    reading = parse_number(inner)
    options = reading.options or {"y": inner}
    if reading.kind == "invalid" or (sign and any(new[0] in "+-" for new in options.values())):
        return INVALID
    kind = "choice" if reading.kind == "choice" else "guess"
    return Reading(kind, {key: sign + value for key, value in options.items()}, why)


# ------------------------------------------------------------------- dates
MONTHS = {name: i + 1 for i, name in enumerate(
    "jan feb mar apr may jun jul aug sep oct nov dec".split())}
MONTHS.update({name: i + 1 for i, name in enumerate(
    "january february march april may june july august september october november december".split())})
MONTHS["sept"] = 9

PARTIAL_ISO = _re(r"\d{4}(-(0[1-9]|1[0-2]))?")                            # 2026 or 2026-03
TIMESTAMP = _re(r"(.*\d)[T ]\d{1,2}:\d{2}.*")                              # 2026-03-12 10:30
YEAR_FIRST = _re(r"(\d{4})([-/])(\d{1,2})\2(\d{1,2})")                    # 2026/3/12
NUMERIC = _re(r"(\d{1,2})([-/.])(\d{1,2})\2(\d{4}|\d{2})")                # 12/03/2026
DAY_NAME = _re(r"(\d{1,2})[- ]([A-Za-z]+)[- ,]+(\d{4}|\d{2})")            # 12-Mar-26
NAME_DAY = _re(r"([A-Za-z]+) (\d{1,2}),? (\d{4}|\d{2})")                  # Mar 12, 2026


def _iso(year: str, month: int, day: str) -> Optional[str]:
    """ISO date, or None if that day does not exist."""
    full_year = int(year)
    if len(year) == 2:
        full_year += 1900 if full_year >= CENTURY_PIVOT else 2000
    try:
        return date(full_year, month, int(day)).isoformat()
    except ValueError:
        return None


def parse_date(text: str) -> Reading:
    if not DIGIT.search(text):
        return INVALID
    if PARTIAL_ISO.fullmatch(text):
        return Reading("plain")
    if match := TIMESTAMP.fullmatch(text):
        day = parse_date(match[1])      # left as it is: a plain date would lose the time
        return INVALID if day.kind == "invalid" else Reading("plain", evidence=day.evidence)
    if match := YEAR_FIRST.fullmatch(text):
        year, _, month, day = match.groups()
        iso, evidence = _iso(year, int(month), day), ""
    elif match := NUMERIC.fullmatch(text):
        first, separator, second, year = match.groups()
        if separator == "." and len(year) == 2:
            return INVALID              # 1.2.10 is more likely a version number
        day_first, month_first = _iso(year, int(second), first), _iso(year, int(first), second)
        if day_first and month_first and day_first != month_first:
            return Reading("choice", {"d": day_first, "m": month_first},
                           "could be day/month or month/day")
        iso = day_first or month_first
        evidence = "" if first == second else ("d" if day_first else "m")
    elif match := DAY_NAME.fullmatch(text) or NAME_DAY.fullmatch(text):
        first, second, year = match.groups()
        day, name = (first, second) if first.isdigit() else (second, first)
        iso, evidence = _iso(year, MONTHS.get(name.lower(), 0), day), ""
    else:
        return INVALID
    if iso is None:
        return INVALID
    if iso == text:
        return Reading("plain")
    if len(year) == 2:
        return Reading("guess", {"y": iso}, "the century is assumed", evidence)
    return Reading("clear", {"y": iso}, "not in YYYY-MM-DD form", evidence)


# ------------------------------------------------------------ Excel damage
EXCEL_ROUNDED = _re(r"\d(\.\d+)?E\+\d{2,}")  # 8.90123E+12: how Excel shows numbers over 11 digits
EXCEL_DAY = _re(r"[2-5]\d{4}")


def excel_day(text: str) -> Optional[str]:
    """Excel stores dates as days since 1899-12-30, so 46188 is 2026-06-15.
    Only accepts 1954 to 2064 (20000-60000); other numbers are unlikely to be dates."""
    if EXCEL_DAY.fullmatch(text):
        return (date(1899, 12, 30) + timedelta(days=int(text))).isoformat()
    return None
