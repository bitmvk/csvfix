#!/usr/bin/env python3
"""Measure CSVFix against the answer key and a naive pandas baseline."""
import argparse
import json
import os
import time
from collections import defaultdict

import pandas as pd

from csvfix.rules import ALL_RULES, ROW_RULES, Settings, analyse, check
from csvfix.table import load_table
from make_corrupt import corrupt, gen_clean

CRITERIA = {"recall": 0.85, "precision": 0.90, "max_false_flags_clean": 5, "max_seconds_100k": 5}


def score(flags, key):
    """flags/key: (category, column, row) triples -> recall, precision, per-category recall, false flags."""
    truth, found = {tuple(k.values()) for k in key}, set(flags)
    hits = found & truth
    per = defaultdict(lambda: [0, 0])
    for category, column, row in truth:
        per[category][1] += 1
        per[category][0] += (category, column, row) in found
    return (len(hits) / len(truth), len(hits) / len(found) if found else 1.0,
            {c: round(h / t, 3) for c, (h, t) in per.items()}, len(found - truth))


def baseline_flags(path):
    """What a quick pandas check finds: null cells and exact duplicate rows."""
    df = pd.read_csv(path)
    flags = [("missing", col, int(i) + 2) for col in df.columns for i in df.index[df[col].isnull()]]
    return flags + [("duplicates", "*", int(i) + 2) for i in df.index[df.duplicated()]]


def csvfix_flags(path):
    table = load_table(path)
    everything = {col: Settings(frozenset(ALL_RULES)) for col in range(len(table.headers))}
    issues = check(table, analyse(table, everything), ROW_RULES)
    return [(i.rule, i.column, i.row) for i in issues]


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", default="examples")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--big", action="store_true", help="also time a 100,000-row file")
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)

    clean = gen_clean(1000, a.seed)
    bad, key = corrupt(clean, a.seed + 1)
    clean.to_csv(f"{a.out}/clean.csv", index=False)
    bad.to_csv(f"{a.out}/corrupted.csv", index=False)
    with open(f"{a.out}/answer_key.json", "w") as f:
        json.dump(key, f, indent=1)

    false_clean = len(csvfix_flags(f"{a.out}/clean.csv"))
    recall, precision, per, false_flags = score(csvfix_flags(f"{a.out}/corrupted.csv"), key)
    b_recall, b_precision, b_per, _ = score(baseline_flags(f"{a.out}/corrupted.csv"), key)
    result = {"injected": len(key), "false_flags_on_clean_file": false_clean,
              "csvfix": {"recall": round(recall, 3), "precision": round(precision, 3),
                         "false_flags": false_flags, "per_category_recall": per},
              "baseline": {"recall": round(b_recall, 3), "precision": round(b_precision, 3),
                           "per_category_recall": b_per}}

    if a.big:
        big, _ = corrupt(gen_clean(100_000, a.seed), a.seed + 1, 2500, 2000, 2000, 2000, 1500,
                         1000, 1000, 1000, 1000)
        path = f"{a.out}/big.csv"
        big.to_csv(path, index=False)
        t = time.perf_counter()
        csvfix_flags(path)
        result["seconds_100k_rows"] = round(time.perf_counter() - t, 2)
        os.remove(path)

    with open(f"{a.out}/results.json", "w") as f:
        json.dump(result, f, indent=2)
    print(json.dumps(result, indent=2))
    checks = {"recall": recall >= CRITERIA["recall"], "precision": precision >= CRITERIA["precision"],
              "clean_false_flags": false_clean <= CRITERIA["max_false_flags_clean"]}
    if a.big:
        checks["speed_100k"] = result["seconds_100k_rows"] < CRITERIA["max_seconds_100k"]
    print("\nSuccess criteria:", ", ".join(f"{k}={'PASS' if v else 'FAIL'}" for k, v in checks.items()))


if __name__ == "__main__":
    main()
