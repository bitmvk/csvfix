"""Detection logic. Every rule is simple and inspectable (no ML).

Row numbers in issues are CSV line numbers: the header is line 1, so the first
data row is line 2. ``row=None`` means the issue concerns the whole column.
"""
from __future__ import annotations

import csv
import io
import sys
import time
from collections import Counter
from dataclasses import asdict, dataclass
from datetime import datetime
from functools import lru_cache
from typing import Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

MISSING_TOKENS = frozenset({"", "na", "n/a", "nan", "null", "none", "-", "--", "?"})
TYPE_THRESHOLD = 0.80   # share of non-missing values that must parse to win a type
IQR_K = 1.5             # outlier fence: Q1 - K*IQR .. Q3 + K*IQR
MIN_OUTLIER_N = 8       # too few numbers -> quartiles are meaningless
HEADER_OFFSET = 2       # dataframe index 0 is CSV line 2

# date "shape" -> strptime formats that can produce it (day-first listed first)
DATE_FORMATS: Dict[str, Tuple[str, ...]] = {
    "YYYY-NN-NN": ("%Y-%m-%d",),
    "YYYY/NN/NN": ("%Y/%m/%d",),
    "NN/NN/YYYY": ("%d/%m/%Y", "%m/%d/%Y"),
    "NN-NN-YYYY": ("%d-%m-%Y", "%m-%d-%Y"),
    "NN.NN.YYYY": ("%d.%m.%Y", "%m.%d.%Y"),
    "NN-Mon-NN": ("%d-%b-%y", "%d-%B-%y"),
    "NN-Mon-YYYY": ("%d-%b-%Y", "%d-%B-%Y"),
    "NN Mon YYYY": ("%d %b %Y", "%d %B %Y"),
    "Mon NN, YYYY": ("%b %d, %Y", "%B %d, %Y"),
}
AMBIGUOUS_SHAPES = frozenset({"NN/NN/YYYY", "NN-NN-YYYY", "NN.NN.YYYY"})

FIXES: Dict[str, str] = {
    "missing": "impute (median for numbers, mode for text) or drop the row",
    "duplicate": "drop the duplicate row",
    "near_duplicate": "review; likely the same record with case/spacing differences",
    "type_clash": "correct manually or treat as missing",
    "outlier": "verify against source; cap, correct or remove if it is an error",
    "date_format": "convert all dates to ISO YYYY-MM-DD",
    "date_ambiguous": "confirm whether DD/MM or MM/DD, then convert to ISO",
}


@dataclass(frozen=True)
class Issue:
    category: str
    column: str            # "*" for whole-row issues such as duplicates
    row: Optional[int]
    value: str = ""
    detail: str = ""

    @property
    def suggested_fix(self) -> str:
        return FIXES[self.category]

    def to_dict(self) -> dict:
        d = asdict(self)
        d["suggested_fix"] = self.suggested_fix
        return d


@dataclass
class ColumnProfile:
    column: str
    type: str
    issue_counts: Dict[str, int]


@dataclass
class Report:
    rows: int
    columns: List[ColumnProfile]
    issues: List[Issue]
    seconds: float

    def category_counts(self) -> Dict[str, int]:
        return dict(Counter(i.category for i in self.issues))

    def to_dict(self) -> dict:
        return {"rows": self.rows, "seconds": self.seconds,
                "columns": [asdict(c) for c in self.columns],
                "issues": [i.to_dict() for i in self.issues]}


# ----------------------------------------------------------------- loading
def _sniff_delimiter(sample: str) -> str:
    try:
        return csv.Sniffer().sniff(sample, delimiters=",;\t|").delimiter
    except csv.Error:
        return ","


def load_csv(path: str) -> pd.DataFrame:
    """Read every column as text. ``-`` reads stdin. Tries UTF-8, then Latin-1."""
    options = dict(dtype=str, keep_default_na=False)
    if path == "-":
        text = sys.stdin.read()
        return pd.read_csv(io.StringIO(text), sep=_sniff_delimiter(text[:8192]), **options)
    for encoding in ("utf-8-sig", "latin-1"):
        try:
            with open(path, "r", encoding=encoding, newline="") as f:
                sep = _sniff_delimiter(f.read(8192))
            return pd.read_csv(path, encoding=encoding, sep=sep, **options)
        except UnicodeDecodeError:
            continue
    raise UnicodeError(f"could not decode {path} as UTF-8 or Latin-1")


# ----------------------------------------------------------------- helpers
def missing_mask(s: pd.Series) -> pd.Series:
    return s.str.strip().str.lower().isin(MISSING_TOKENS)


def shape_of(s: pd.Series) -> pd.Series:
    """'12-Mar-26' -> 'NN-Mon-NN'; '2026-03-12' -> 'YYYY-NN-NN'."""
    return (s.str.replace(r"[A-Za-z]+", "Mon", regex=True)
             .str.replace(r"\d{4}", "YYYY", regex=True)
             .str.replace(r"\d{1,2}", "NN", regex=True))


@lru_cache(maxsize=None)
def date_candidates(value: str, shape: str) -> Tuple[datetime, ...]:
    """Distinct dates this text can mean (2 for an unresolvable DD/MM vs MM/DD)."""
    found: List[datetime] = []
    for fmt in DATE_FORMATS.get(shape, ()):
        try:
            d = datetime.strptime(value, fmt)
        except ValueError:
            continue
        if d not in found:
            found.append(d)
    return tuple(found)


def day_month_parts(vals: pd.Series) -> pd.DataFrame:
    """First and second number of NN?NN?YYYY dates, as integers."""
    return vals.str.extract(r"(\d{1,2})\D(\d{1,2})\D\d{4}").dropna().astype(int)


def _line(index) -> int:
    return int(index) + HEADER_OFFSET


# ------------------------------------------------------- per-column checks
def _numeric_issues(name, raw, vals, num, col_type) -> List[Issue]:
    issues = [Issue("type_clash", name, _line(i), raw[i], f"not a valid {col_type}")
              for i in vals.index[num.isna()]]
    x = num.dropna()
    if len(x) >= MIN_OUTLIER_N:
        q1, q3 = x.quantile(0.25), x.quantile(0.75)
        iqr = q3 - q1
        if iqr > 0:
            lo, hi = q1 - IQR_K * iqr, q3 + IQR_K * iqr
            issues += [Issue("outlier", name, _line(i), raw[i], f"outside [{lo:.4g}, {hi:.4g}]")
                       for i in x.index[(x < lo) | (x > hi)]]
    return issues


def _date_issues(name, raw, vals, shapes, ok) -> List[Issue]:
    issues: List[Issue] = []
    dominant = shapes[ok].value_counts().idxmax()
    for i in vals.index:
        if not ok[i]:
            issues.append(Issue("type_clash", name, _line(i), raw[i], "not a valid date"))
        elif shapes[i] != dominant:
            issues.append(Issue("date_format", name, _line(i), raw[i],
                                f"format {shapes[i]} differs from dominant {dominant}"))
    if dominant in AMBIGUOUS_SHAPES:
        parts = day_month_parts(vals[ok & (shapes == dominant)])
        first_big, second_big = (parts[0] > 12).any(), (parts[1] > 12).any()
        if first_big and second_big:
            issues.append(Issue("date_format", name, None, "", "mixed DD/MM and MM/DD in same column"))
        elif not first_big and not second_big:
            n = int(((parts[0] <= 12) & (parts[1] <= 12)).sum())
            issues.append(Issue("date_ambiguous", name, None, "",
                                f"{n} values like 03/04/2026 cannot be read as DD/MM or MM/DD"))
    return issues


def analyze_column(name: str, raw: pd.Series) -> Tuple[str, List[Issue]]:
    """Return (inferred type, issues) for one column of text values."""
    text = raw.str.strip()
    missing = missing_mask(raw)
    issues = [Issue("missing", name, _line(i), raw[i]) for i in raw.index[missing]]
    vals = text[~missing]
    if vals.empty:
        return "empty", issues

    num = pd.to_numeric(vals, errors="coerce")
    num = num.where(np.isfinite(num))
    if num.notna().mean() >= TYPE_THRESHOLD:
        col_type = "int" if (num.dropna() % 1 == 0).all() else "float"
        return col_type, issues + _numeric_issues(name, raw, vals, num, col_type)

    shapes = shape_of(vals)
    cache = {p: bool(date_candidates(*p)) for p in set(zip(vals, shapes))}
    ok = pd.Series([cache[p] for p in zip(vals, shapes)], index=vals.index)
    if ok.mean() >= TYPE_THRESHOLD:
        return "date", issues + _date_issues(name, raw, vals, shapes, ok)
    return "text", issues


# --------------------------------------------------------------- profiling
def profile_df(df: pd.DataFrame, near: bool = False) -> Report:
    start = time.perf_counter()
    issues: List[Issue] = []
    columns: List[ColumnProfile] = []
    for name in df.columns:
        col_type, found = analyze_column(name, df[name])
        issues += found
        columns.append(ColumnProfile(name, col_type, dict(Counter(i.category for i in found))))

    exact = df.duplicated(keep="first")
    issues += [Issue("duplicate", "*", _line(i), detail="exact copy of an earlier row")
               for i in df.index[exact]]
    if near:
        norm = df.apply(lambda c: c.str.strip().str.lower().str.replace(r"\s+", " ", regex=True))
        near_dup = norm.duplicated(keep="first") & ~exact
        issues += [Issue("near_duplicate", "*", _line(i), detail="same after lowercase/trim")
                   for i in df.index[near_dup]]
    return Report(len(df), columns, issues, round(time.perf_counter() - start, 3))


def profile_file(path: str, near: bool = False) -> Report:
    return profile_df(load_csv(path), near)
