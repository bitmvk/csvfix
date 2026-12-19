"""Conservative cleaning. Produces a NEW dataframe; never edits the input file.

What it changes:   standard missing tokens -> blank, invalid values -> blank,
                   dates -> ISO YYYY-MM-DD (only when the meaning is certain),
                   rows that were exact duplicates dropped, optional imputation.
What it never does: touch outliers (they may be real) or guess ambiguous dates.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Optional, Tuple

import pandas as pd

from .core import (AMBIGUOUS_SHAPES, HEADER_OFFSET, Report, date_candidates,
                   day_month_parts, missing_mask, shape_of)


@dataclass
class FixLog:
    missing_standardized: int = 0
    invalid_blanked: int = 0
    dates_converted: int = 0
    dates_skipped_ambiguous: int = 0
    duplicates_dropped: int = 0
    values_imputed: int = 0

    def to_dict(self) -> dict:
        return asdict(self)


def _resolve_order(vals: pd.Series, dayfirst: Optional[bool]) -> Optional[bool]:
    """True = DD/MM, False = MM/DD, None = cannot tell."""
    if dayfirst is not None:
        return dayfirst
    parts = day_month_parts(vals[shape_of(vals).isin(AMBIGUOUS_SHAPES)])
    first_big, second_big = (parts[0] > 12).any(), (parts[1] > 12).any()
    if first_big != second_big:
        return bool(first_big)
    return None


def _convert_dates(col: pd.Series, dayfirst: Optional[bool]) -> Tuple[pd.Series, int, int]:
    present = ~missing_mask(col)
    vals = col[present].str.strip()
    shapes = shape_of(vals)
    order = _resolve_order(vals, dayfirst)
    mapping, ambiguous = {}, set()
    for value, shape in set(zip(vals, shapes)):
        found = date_candidates(value, shape)
        if len(found) == 1:
            mapping[value] = found[0].strftime("%Y-%m-%d")
        elif len(found) == 2 and order is not None:
            mapping[value] = found[0 if order else 1].strftime("%Y-%m-%d")
        elif len(found) == 2:
            ambiguous.add(value)
    new = vals.map(mapping).fillna(vals)
    changed = int((new != vals).sum())
    out = col.copy()
    out[present] = new
    return out, changed, int(vals.isin(ambiguous).sum())


def clean_df(df: pd.DataFrame, report: Report, dayfirst: Optional[bool] = None,
             impute: bool = False) -> Tuple[pd.DataFrame, FixLog]:
    """Return (cleaned copy, log). ``report`` must come from profiling this same ``df``."""
    out, log = df.copy(), FixLog()

    for name in out.columns:  # 1. standard blank for every missing token
        mask = missing_mask(out[name])
        log.missing_standardized += int((mask & (out[name] != "")).sum())
        out.loc[mask, name] = ""

    for issue in report.issues:  # 2. invalid values -> blank
        if issue.category == "type_clash":
            out.at[issue.row - HEADER_OFFSET, issue.column] = ""
            log.invalid_blanked += 1

    for col in report.columns:  # 3. dates -> ISO where certain
        if col.type == "date":
            out[col.column], changed, skipped = _convert_dates(out[col.column], dayfirst)
            log.dates_converted += changed
            log.dates_skipped_ambiguous += skipped

    # 4. drop rows that were exact duplicates in the ORIGINAL data (blanking values must
    #    not make different rows look identical and get deleted)
    dup_index = [i.row - HEADER_OFFSET for i in report.issues if i.category == "duplicate"]
    out = out.drop(index=dup_index).reset_index(drop=True)
    log.duplicates_dropped = len(dup_index)

    if impute:  # 5. optional: median for numbers, mode for everything else
        for col in report.columns:
            blank = out[col.column] == ""
            if not blank.any() or blank.all():
                continue
            known = out.loc[~blank, col.column]
            if col.type in ("int", "float"):
                nums = pd.to_numeric(known, errors="coerce")
                median = nums.median()
                fill = str(int(round(median))) if col.type == "int" else f"{median:g}"
            else:
                fill = known.mode().iloc[0]
            out.loc[blank, col.column] = fill
            log.values_imputed += int(blank.sum())
    return out, log
