# CSVFix

A command-line tool that **fixes what is certain, asks about what is not, and never guesses silently.**
Rule-based (no ML), so every change has a one-line reason. Team Cicada 3301.

## The problem
CSV files hide errors that raise no warning: dates with day and month swapped, IDs that lost their
leading zeros, `1,200` that could be 1200 or 1.2. Students and analysts either miss them or clean by hand.
- A scan of 11,117 papers with Excel gene lists found errors caused by Excel in **30.9%** of them
  ([Abeysooriya et al., 2021](https://journals.plos.org/ploscompbiol/article?id=10.1371/journal.pcbi.1008984)).
- In 2020 England's health agency lost **15,841 positive COVID-19 results** to an old Excel row limit
  ([BBC](https://www.bbc.com/news/technology-54423988)).

## Install and run
Python 3.10 or newer. The tool itself has no dependencies.
```
pip install -e .            # installs the `csvfix` command
python -m csvfix --help     # or run it without installing
pip install -e ".[dev]"     # pytest, pandas, numpy: only for tests and the benchmark
```

## Three commands
```
csvfix check examples/demo.csv                                   # 1. report, change nothing
csvfix sanitize examples/demo.csv -o clean.csv --only all        # 2. fix only what is certain
csvfix correct clean.csv -o final.csv --only excel,dates,typos   # 3. ask about the rest
```
`sanitize` and `correct` do nothing until you choose rules with `--only` (names, or `all`); `--skip` leaves
some out. `correct` asks one question per distinct change, not per cell:
```
[1/1] typos · city · 1 row
  "Hyderbad" → "Hyderabad"
  line 10
  why: 1 letter differs from a value used 19 times
  Apply? [y]es / [n]o / [a]ll in this column / [q]uit:
```
| Option | Meaning |
|---|---|
| `check --format json`, `-o report.json` | machine-readable report |
| `check --strict` | exit code 1 if there are issues (for CI) |
| `check --near` | also report rows that differ only in case or spacing |
| `correct --sanitize` | run every sanitize rule first |
| `correct --yes` | no questions: accept suggestions, skip changes that have none |
| `correct --save-answers FILE` | save your answers to reuse on the next file |
| `correct --answers FILE` | reuse saved answers; stop or ask only for new questions |
| `--log FILE` | write every change to a CSV: line, column, rule, before, after, why |
| `--dry-run` | show the changes without writing any file, even with `-o` |
| `--columns a,b` / `--skip-columns a,b` | look only at some columns |
| `--missing TBD,999` | extra words that mean missing |
| `--outlier-range 3` | how far outside the middle half is an outlier (default 1.5) |
| `--force` | overwrite an existing output (never the input) |

### Settings for one column
`--only`, `--skip`, `--missing` and `--outlier-range` can be repeated, and take `COLUMN=VALUE`:
```
csvfix check data.csv --outlier-range 3 --outlier-range salary=5 --missing age=999,0 --skip notes=typos
```
For `--only` and `--outlier-range`, the column's own value replaces the general one. `--skip` and `--missing` add to it.

### The same messy file every month
```
csvfix correct march.csv -o march_clean.csv --only dates,typos --save-answers answers.json
csvfix correct april.csv -o april_clean.csv --only dates,typos --answers answers.json
```
Known problems are fixed without asking. A new one is asked, or stops the run if nobody is there to answer.

Use `-` to read from stdin. Exit codes: 0 ok, 1 issues found with `--strict`, 2 error.

## Rules
A value belongs to `sanitize` only if, **on its own, it has exactly one possible meaning**.

| Rule | `sanitize` (certain) | `correct` (asks) |
|---|---|---|
| `spaces` | trim the ends | |
| `missing` | `N/A`, `-`, `null` → blank in number/date columns | the same in text columns (`NA` may be Namibia) |
| `numbers` | `1,200,000` → `1200000`, `1.234,56` → `1234.56` | `1,200` (1200 or 1.2), `₹3400`, `45%`, `(500)` |
| `dates` | `25/06/2026` → `2026-06-25` | `03/04/2026`, 2-digit years |
| `excel` | | `46140` → `2026-04-28`, `412` → `0412` |
| `typos` | | rare spelling → common one, if 1 letter or only case differs |
| `invalid` | | text in number columns, impossible dates → blank |
| `outliers` | | outside Q1 − 1.5·IQR … Q3 + 1.5·IQR → blank |
| `duplicates` | | drop exact repeats |
| `fill` | | cells already blank → median or most common value |

`check` also reports Excel damage nobody can repair: long numbers rounded to `8.90123E+12`, and files that stop
exactly at Excel's row limit. A column counts as numbers or dates when at least 80% of its values are.

**Safety:** never writes over the input (links and `< file` included); writes to a temporary file first; keeps the
delimiter, encoding, line endings and headers; never fills, blanks or averages IDs.

## How it works
```
file → table.py (load) → rules.py (find proposals) → cli.py → table.py (save)
                             ↑                        check: list them
                         values.py                    sanitize: apply the certain ones
                  (what can this text mean?)          correct: ask about the others
```
All three commands use the same proposals, so the report and the changes cannot disagree. Each column's facts (type,
missing words, the meaning of each distinct value) are worked out once and shared by every rule.
```
csvfix/values.py   the possible meanings of one number or date
csvfix/rules.py    the ten rules; each returns proposals
csvfix/table.py    loading and saving without losing anything
csvfix/cli.py      commands, flags, questions and the report
csvfix/record.py   the change log and saved answers
tests/             155 pytest tests
scripts/           make_corrupt.py (inject known errors), evaluate.py (score against the answer key),
                   evaluate_real.py (score on public datasets)
datasets/          public dirty datasets used for testing
examples/          demo.csv, demo_next_month.csv, and the benchmark files with results.json
```

## Test evidence
Reproduce with `python -m pytest` and `python scripts/evaluate.py --big`.

**Synthetic data:** 1,000 clean rows with 140 injected errors of 9 kinds.

| Metric | Target | CSVFix | Naive pandas (`isnull` + `duplicated`) |
|---|---|---|---|
| Recall | ≥ 85% | **97.1%** (96.4–98.6% over 10 seeds) | 30% |
| Precision | ≥ 90% | **100%** (all 10 seeds) | 100% |
| False flags on the clean file | ≤ 5 | 0 | |
| Check 100,000 rows | < 5 s | about 2 s | |

Every kind scores 100% except **typos, at 60%** (50–80%): words under 5 letters are skipped on purpose.

**Public dirty datasets with a clean copy:** 9 files from 4 datasets, 37,667 wrong cells we did not inject.
The data is in `datasets/`, with its sources in `datasets/README.md`. Reproduce with
`python scripts/evaluate_real.py datasets`.

| | Default settings | With `--missing` for `UNKNOWN`, `ERROR`, `1900-01-01`, `2099-12-31` |
|---|---|---|
| Cells `sanitize` changed | 3,741 | 6,973 |
| ... that were correct before | **0** | **0** |
| ... that now equal the clean copy | 3,726 | 3,855 (3,103 more are blanked missing words) |
| Wrong cells reported by any rule | 62.7% | 69.7% |
| Reports that were right, without blanks and outliers | 14,778 of 14,784 | 17,418 of 17,424 |

- **Recall is below our 85% target here.** We miss units (`12.0 oz`), synonyms (`credit_card`), mixed yes/no styles,
  totals that do not add up, and values that look normal but are wrong.
- The other 15 default changes tidied the format of a cell that also had a second error.
- **Outliers are weak:** only 2,956 of 39,191 flags (7.5%) were real errors. This is why they always need an answer.
- We chose the extra missing words after looking at the data, as a user would after running `check`.

**Robustness:** we ran `check` and `sanitize` on all 40 files of that collection (1.48 million rows, 22.8 million cells).
There were no crashes, no rows or columns were lost, and a second `sanitize` found nothing left to do. The run exposed two
false alarms, now fixed and tested: times after dates (`04/01/2020 03:09`) and codes with letters (`202417H100324`)
were called invalid. In the shark attack file we found a date Excel had turned into `21764`. We read it as 1959-08-02, and
that row's own case number is `1959.08.02`.

**Already clean data:** 11 files (1,078,000 cells) of an IMDb movie dataset.
- `sanitize` changed **0 cells**, which is correct.
- 4,150 cells say `none`, a real severity rating here. `sanitize` leaves them alone; `correct` would ask.
- 5 possible typos flagged, including the genuine `New Orleans. Louisiana`.
- **Failure case:** with the default range, 13,987 outlier flags, nearly all legitimate values in skewed columns such as vote counts.

## Limitations
- We chose the injected errors, so synthetic scores are a regression test. Expect lower recall on real files, as above.
- Dates with a time are recognised but never rewritten, because a plain date would lose the time.
- Short codes in a number column, such as tax class `2A` among `1` and `2`, are reported as invalid. Answer no, or skip
  the column.
- The IQR rule assumes roughly symmetric data. `correct --only all --yes` would blank real outliers.
- Columns with more than 20% bad values are treated as text, so their errors are missed.
- If Excel stripped the leading zeros from every value, nothing is left to reveal it.
- Typos: English-style single-letter slips only, and the right spelling must appear at least 10 times.
- `sanitize` rewrites the values that hint at a column's date or comma style, so running it first can
  remove the suggestion in a later `correct`.
- `--columns` turns `duplicates` off, because it compares whole rows.
- Saved answers match on column name and kind of change. A saved "day first" applies to every ambiguous date
  in that column next time, so check the column still uses the same order.
- The whole file is held in memory. UTF-8 and Latin-1 only; UTF-16 is refused with a message.
- Blank lines in multi-column files and unneeded quotes are not kept. Short rows are padded with blanks.

## Member contributions
- **Malyala Sahithi Purna** and **Ainesh Godse**: data acquisition and cleaning rules
- **Mullangi Vivekananda** and **Kartik Adhiraju**: planning and coding

## Changes to the concept note
- **Report only → report, sanitize, correct.** Our first version had one `fix` command that mixed safe changes with
  guesses. We split it by certainty, so nothing uncertain changes without approval.
- **pandas → Python's `csv` module.** `pandas.read_csv` shifted columns when rows ended in a comma and hid real line
  numbers. pandas is now only the baseline in the benchmark.
- **Command line only.** The concept note said "CLI tool/web application"; we chose reliability over a second interface.
- **Near duplicates** are reported with `--near` but never changed, as they need human review.
