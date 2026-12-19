"""Measure CSVFix on public dirty datasets that come with a clean copy to compare against.

    git archive origin/sampledata datasets | tar -x -C /some/folder
    python scripts/evaluate_real.py /some/folder/datasets
"""
import sys
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from csvfix.cli import run_sanitize
from csvfix.rules import ALL_RULES, Settings, analyse, find
from csvfix.table import load_table

PAIRS = [("raha_beers/dirty", "raha_beers/clean"), ("raha_movies_1/dirty", "raha_movies_1/clean")]
PAIRS += [(f"dirty_ecommerce/{t}", f"dirty_ecommerce/{t}_clean")
          for t in ("customers", "orders", "order_items", "products")]
PAIRS += [(f"retail_dirty_curriculum/dirty_{t}", f"retail_dirty_curriculum/clean_{t}")
          for t in ("cafe_pos", "excel_export", "retail_store")]
# These datasets write missing values in ways we cannot assume for every file.
MISSING = frozenset({"unknown", "error", "1900-01-01", "2099-12-31"})


def same(a: str, b: str) -> bool:
    """12 and 12.0 are the same value."""
    try:
        return a == b or float(a) == float(b)
    except ValueError:
        return False


def measure(dirty_path: Path, clean_path: Path, missing: frozenset = frozenset()) -> Counter:
    table, clean_table = load_table(str(dirty_path)), load_table(str(clean_path))
    before, clean = list(table.rows()), {}
    for record in clean_table.rows():
        clean.setdefault(record[0], record)     # the first column is the key in all of them
    expected, seen = {}, set()                  # repeated keys and junk rows have no known answer
    for row, record in enumerate(before):
        if record[0] in clean and record[0] not in seen:
            expected[row] = clean[record[0]]
        seen.add(record[0])
    wrong = {(row, col) for row, truth in expected.items()
             for col, value in enumerate(before[row]) if not same(value, truth[col])}

    settings = {col: Settings(frozenset(ALL_RULES), missing) for col in range(len(table.headers))}
    columns = analyse(table, settings)
    flagged = {rule: {(row, p.column) for p in find(table, rule, columns, frozenset())
                      for row in p.cells if row in expected}
               for rule in ALL_RULES if rule != "fill"}
    outliers = flagged.pop("outliers")
    errors = set().union(*flagged.values())     # blanks and outliers are questions, not errors
    blank = {(row, col) for row in expected for col, value in enumerate(before[row]) if not value.strip()}

    run_sanitize(table, settings, preview=False)
    after = list(table.rows())
    changed = {(row, col) for row in expected for col, value in enumerate(after[row]) if value != before[row][col]}
    return Counter({
        "wrong": len(wrong), "flagged": len(errors), "flagged_right": len(errors & wrong),
        "found": len((errors | blank | outliers) & wrong),
        "changed": len(changed), "matches_clean": sum(same(after[r][c], expected[r][c]) for r, c in changed),
        "blanked": sum(after[r][c] == "" and not same("", expected[r][c]) for r, c in changed),
        "was_correct": len(changed - wrong)})


def report(title: str, results: list) -> None:
    print(f"\n{title}")
    print(f"{'file':42} {'wrong':>7} {'found':>7} {'flagged':>8} {'right':>7} | sanitize: "
          f"{'changed':>7} {'= clean':>7} {'blanked':>7} {'broke a correct cell':>20}")
    for name, r in results + [("TOTAL", sum((r for _, r in results), Counter()))]:
        print(f"{name:42} {r['wrong']:7} {r['found']:7} {r['flagged']:8} {r['flagged_right']:7} |           "
              f"{r['changed']:7} {r['matches_clean']:7} {r['blanked']:7} {r['was_correct']:20}")


def main() -> None:
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    folder = Path(sys.argv[1])
    dirty, clean = ([folder / f"{pair[i]}.csv" for pair in PAIRS] for i in (0, 1))
    names = [pair[0] for pair in PAIRS]
    with ProcessPoolExecutor() as pool:
        plain = pool.map(measure, dirty, clean)
        listed = pool.map(measure, dirty, clean, [MISSING] * len(PAIRS))
        report("Default settings", list(zip(names, plain)))
        report("With --missing UNKNOWN, ERROR, 1900-01-01 and 2099-12-31", list(zip(names, listed)))


if __name__ == "__main__":
    main()
