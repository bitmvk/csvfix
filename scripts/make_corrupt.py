#!/usr/bin/env python3
"""Generate a clean dataset, inject known errors, and save an answer key."""
import argparse
import json
import os

import numpy as np
import pandas as pd

FIRST = ["Asha", "Ravi", "Meera", "Karan", "Sita", "Arjun", "Divya", "Rohit", "Neha", "Imran"]
LAST = ["Rao", "Sharma", "Reddy", "Khan", "Iyer", "Patel", "Das", "Nair", "Singh", "Gupta"]
CITIES = ["Hyderabad", "Pune", "Chennai", "Delhi", "Mumbai", "Kolkata"]
NUM_COLS = ["age", "salary", "score"]
MISSING_TOKENS = ["", "NA", "N/A", "null", "-"]
CLASH_TEXT = ["abc", "twenty", "N.A.", "unknown", "??"]
DATE_FORMATS = ["%d/%m/%Y", "%d-%b-%y", "%b %d, %Y"]


def gen_clean(n=1000, seed=0):
    rng = np.random.default_rng(seed)
    dates = pd.to_datetime("2015-01-01") + pd.to_timedelta(rng.integers(0, 3650, n), unit="D")
    df = pd.DataFrame({
        "id": np.arange(1, n + 1),
        "name": [f"{rng.choice(FIRST)} {rng.choice(LAST)}" for _ in range(n)],
        "age": rng.integers(18, 61, n),
        "salary": rng.integers(300_000, 1_200_001, n),
        "city": rng.choice(CITIES, n),
        "join_date": dates.strftime("%Y-%m-%d"),
        "score": np.round(rng.uniform(0, 100, n), 1),
    })
    return df.astype(str)


def corrupt(df, seed=1, n_missing=25, n_dup=20, n_clash=20, n_out=20, n_date=15,
            n_space=10, n_number=10, n_typo=10, n_excel=10):
    """Return (corrupted copy, answer key). Each injected cell is touched at most once."""
    rng = np.random.default_rng(seed)
    df, n, used, key = df.copy(), len(df), set(), []

    def pick(cols, k):
        cells = []
        while len(cells) < k:
            cell = (int(rng.integers(0, n)), str(rng.choice(cols)))
            if cell not in used:
                used.add(cell)
                cells.append(cell)
        return cells

    def record(category, row, col):
        key.append({"category": category, "column": col, "row": row + 2})

    for row, col in pick(list(df.columns), n_missing):
        df.at[row, col] = str(rng.choice(MISSING_TOKENS))
        record("missing", row, col)
    for row, col in pick(NUM_COLS, n_clash):
        df.at[row, col] = str(rng.choice(CLASH_TEXT))
        record("invalid", row, col)
    outlier_ranges = {"age": (150, 300), "salary": (5_000_000, 9_000_000), "score": (400, 900)}
    for row, col in pick(NUM_COLS, n_out):
        df.at[row, col] = str(int(rng.integers(*outlier_ranges[col])))
        record("outliers", row, col)
    for row, col in pick(["join_date"], n_date):
        date = pd.to_datetime(df.at[row, col])
        df.at[row, col] = date.strftime(str(rng.choice(DATE_FORMATS)))
        record("dates", row, col)
    for row, col in pick(["name", "city"], n_space):
        df.at[row, col] += " "
        record("spaces", row, col)
    for row, col in pick(["salary"], n_number):
        df.at[row, col] = f"{int(df.at[row, col]):,}"
        record("numbers", row, col)
    for row, col in pick(["city"], n_typo):  # drop one letter, not the first
        word = df.at[row, col]
        cut = int(rng.integers(1, len(word)))
        df.at[row, col] = word[:cut] + word[cut + 1:]
        record("typos", row, col)
    for row, col in pick(["join_date"], n_excel):  # Excel's day number
        df.at[row, col] = str((pd.to_datetime(df.at[row, col]) - pd.Timestamp("1899-12-30")).days)
        record("excel", row, col)

    touched = {row for row, _ in used}
    sources = rng.choice([i for i in range(n) if i not in touched], n_dup, replace=False)
    df = pd.concat([df, df.loc[sources]], ignore_index=True)
    key += [{"category": "duplicates", "column": "*", "row": n + k + 2} for k in range(n_dup)]
    return df, key


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--rows", type=int, default=1000)
    ap.add_argument("--out", default="examples")
    ap.add_argument("--seed", type=int, default=0)
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    clean = gen_clean(a.rows, a.seed)
    bad, key = corrupt(clean, a.seed + 1)
    clean.to_csv(f"{a.out}/clean.csv", index=False)
    bad.to_csv(f"{a.out}/corrupted.csv", index=False)
    with open(f"{a.out}/answer_key.json", "w") as f:
        json.dump(key, f, indent=1)
    print(f"Wrote clean.csv, corrupted.csv, answer_key.json to {a.out}/ ({len(key)} injected errors)")


if __name__ == "__main__":
    main()
