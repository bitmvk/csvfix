"""The optional flags: --log, --columns, --answers, --dry-run, --missing, --outlier-range."""
import csv
import io
import json

import pytest

from conftest import column

TYPOS = column("city", ["Hyderabad"] * 30 + ["Hyderbad"])


def test_log_lists_every_change(run, tmp_path):
    log = tmp_path / "log.csv"
    run("correct", "a,n\nx,\"1,200,000\"\nx,\"1,200,000\"\ny,abc\n" + "".join(f"z,{n}\n" for n in (5, 9, 4, 8, 6, 7)), "--only", "duplicates,invalid",
        "--sanitize", "--yes", "--log", str(log))
    rows = list(csv.DictReader(io.StringIO(log.read_text())))
    assert [(r["line"], r["column"], r["rule"], r["before"], r["after"]) for r in rows[:3]] == [
        ("2", "n", "numbers", "1,200,000", "1200000"), ("3", "n", "numbers", "1,200,000", "1200000"),
        ("3", "*", "duplicates", "x,1200000", "(row dropped)")]
    assert (rows[-1]["rule"], rows[-1]["before"], rows[-1]["after"]) == ("invalid", "abc", "")


def test_columns_limit_every_command(run, issues):
    text = "a,b\n x, y\n x, y\n"
    assert {c for _, _, c, _ in issues(text, "--columns", "a")} == {"a"}
    assert run("sanitize", text, "--only", "all", "--columns", "b").csv == "a,b\n x,y\n x,y\n"
    assert run("sanitize", text, "--only", "all", "--skip-columns", "b").csv == "a,b\nx, y\nx, y\n"
    assert run("correct", text, "--only", "all", "--columns", "a", "--yes").csv == text  # no rows dropped


def test_bad_column_choices(run):
    result = run("check", "a,b\n1,2\n", "--columns", "c")
    assert result.code == 2 and "a, b" in result.err
    assert run("check", "a\n1\n", "--skip-columns", "a").code == 2
    assert run("correct", "a,b\n1,2\n", "--only", "duplicates", "--columns", "a", "--yes").code == 2


def test_answers_are_reused_and_only_new_questions_are_asked(run, tmp_path):
    saved = str(tmp_path / "answers.json")
    run("correct", TYPOS, "--only", "typos", "--save-answers", saved, answers=["y"])
    assert json.loads(open(saved).read())["answers"] == [
        {"rule": "typos", "column": "city", "change": "Hyderbad → Hyderabad", "answer": "y"}]

    again = run("correct", TYPOS, "--only", "typos", "--answers", saved)  # no terminal needed
    assert again.code == 0 and "Hyderbad" not in again.csv and "Reused 1 saved answer" in again.out

    more = TYPOS + "Hyderabd\n"
    stopped = run("correct", more, "--only", "typos", "--answers", saved)
    assert stopped.code == 2 and stopped.csv is None and "Hyderabd" in stopped.err

    asked = run("correct", more, "--only", "typos", "--answers", saved, "--save-answers", saved, answers=["n"])
    assert asked.out.count("why:") == 1 and asked.csv.endswith("Hyderabad\nHyderabd\n")
    assert len(json.loads(open(saved).read())["answers"]) == 2


def test_date_order_is_remembered(run, tmp_path):
    saved = str(tmp_path / "answers.json")
    run("correct", "d\n03/04/2026\n01/02/2026\n", "--only", "dates", "--save-answers", saved, answers=["d"])
    result = run("correct", "d\n05/06/2026\n07/08/2026\n", "--only", "dates", "--answers", saved)
    assert result.csv == "d\n2026-06-05\n2026-08-07\n"


def test_yes_does_not_save_answers_nobody_gave(run, tmp_path):
    saved = tmp_path / "answers.json"
    run("correct", TYPOS, "--only", "typos", "--yes", "--save-answers", str(saved))
    assert json.loads(saved.read_text()) == {"answers": []}


@pytest.mark.parametrize("content", ["not json", "[]", '{"answers": [{"rule": "typos"}]}'])
def test_broken_answers_file(run, tmp_path, content):
    saved = tmp_path / "answers.json"
    saved.write_text(content)
    result = run("correct", TYPOS, "--only", "typos", "--answers", str(saved))
    assert result.code == 2 and "answers file" in result.err


def test_extra_files_cannot_overwrite_anything(run, tmp_path):
    text = "a\n x\n"
    for target in ("in.csv", "out.csv"):  # the input, and the main output
        assert run("sanitize", text, "--only", "all", "--force", "--log", str(tmp_path / target)).code == 2
    assert (tmp_path / "in.csv").read_text() == text


def test_missing_words(run, issues):
    text = "n,t\n999,TBD\n5,x\n6,y\ntbd,z\n"
    assert run("sanitize", text, "--only", "missing", "--missing", "TBD,999").csv == "n,t\n,\n5,x\n6,y\n,z\n"
    assert run("sanitize", text, "--only", "missing").csv == text


def test_outlier_range(issues, run):
    text = column("n", [str(n) for n in (5, 9, 4, 8, 6, 7, 5, 6, 8, 15)])
    assert issues(text, "--only", "outliers") == {("outliers", "correct", "n", 11)}
    assert issues(text, "--only", "outliers", "--outlier-range", "3") == set()
    assert run("check", text, "--outlier-range", "0").code == 2


def test_repeated_headers_are_told_apart(issues):
    assert issues("a,a\n x,y\n") == {("spaces", "sanitize", "a (column 1)", 2)}


def test_dry_run_shows_changes_and_writes_nothing(run, tmp_path):
    safe = run("sanitize", "a\n x\n", "--only", "all", "--dry-run")
    assert safe.code == 0 and '" x" → "x"' in safe.out and "nothing was written" in safe.out
    asked = run("correct", TYPOS, "--only", "typos", "--dry-run")  # needs no terminal
    assert asked.code == 0 and '"Hyderbad" → "Hyderabad"' in asked.out
    assert [p.name for p in tmp_path.iterdir()] == ["in.csv"]
    extra = ("-o", str(tmp_path / "out.csv"), "--log", str(tmp_path / "log.csv"))
    assert run("sanitize", "a\n x\n", "--only", "all", "--dry-run", *extra).code == 0
    assert [p.name for p in tmp_path.iterdir()] == ["in.csv"]


def test_output_is_required_without_dry_run(tmp_path, capsys):
    from csvfix.cli import main
    source = tmp_path / "in.csv"
    source.write_text("a\n x\n")
    assert main(["sanitize", str(source), "--only", "all"]) == 2 and "-o" in capsys.readouterr().err


TWO = "age,pay\n" + "".join(f"{n},{n}\n" for n in (5, 9, 4, 8, 6, 7, 5, 6, 8, 15))


def test_outlier_range_for_one_column(issues):
    def flagged(*options):
        return {c for _, _, c, _ in issues(TWO, "--only", "outliers", *options)}
    assert flagged() == {"age", "pay"}
    assert flagged("--outlier-range", "pay=3") == {"age"}
    assert flagged("--outlier-range", "3", "--outlier-range", "pay=1.5") == {"pay"}


def test_rules_for_one_column(issues, run):
    text = "a,b\n x, 1\n y, 2\n"
    assert {c for _, _, c, _ in issues(text, "--skip", "a=spaces")} == {"b"}
    assert run("sanitize", text, "--only", "b=spaces").csv == "a,b\n x,1\n y,2\n"
    both = run("sanitize", "a,b\n N/A, N/A\n1,1\n2,2\n", "--only", "spaces", "--only", "b=spaces,missing")
    assert both.csv == "a,b\nN/A,\n1,1\n2,2\n"


def test_missing_words_for_one_column(run):
    text = "age,pay\n999,999\n5,6\n6,7\n"
    assert run("sanitize", text, "--only", "missing", "--missing", "age=999").csv == "age,pay\n,999\n5,6\n6,7\n"


@pytest.mark.parametrize("option", [("--skip", "nope=typos"), ("--only", "a=nope"), ("--outlier-range", "a=big")])
def test_bad_column_settings(run, option):
    assert run("check", "a,b\n1,2\n", *option).code == 2
