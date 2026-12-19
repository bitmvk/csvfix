import json

from conftest import column

NUMBERS = [str(n * 3) for n in range(1, 13)]


def test_each_rule_is_reported_with_the_command_that_handles_it(issues):
    n = [" 1", "NA", "1,200,000", "1,200", "abc", ""] + NUMBERS * 2
    found = {(rule, command) for rule, command, *_ in issues(column("n", n))}
    assert found == {("spaces", "sanitize"), ("missing", "sanitize"), ("numbers", "sanitize"),
                     ("numbers", "correct"), ("invalid", "correct"), ("missing", "correct"),
                     ("outliers", "correct"), ("duplicates", "correct")}


def test_dates_and_impossible_dates(issues):
    found = issues(column("d", ["2026-01-01"] * 8 + ["25/06/2026", "03/04/2026", "2026-02-31"]), "--skip", "duplicates")
    assert found == {("dates", "sanitize", "d", 10), ("dates", "correct", "d", 11), ("invalid", "correct", "d", 12)}


def test_missing_word_in_a_text_column_is_a_judgement_call(issues):
    assert issues("country\nNA\nIndia\nNepal\n") == {("missing", "correct", "country", 2)}


def test_clean_file_has_no_issues_and_strict_passes(run):
    result = run("check", "id,city\n1,Pune\n2,Delhi\n", "--strict")
    assert result.code == 0 and "0 issues" in result.out


def test_strict_exit_code(run):
    assert run("check", "a\n x\n", "--strict").code == 1
    assert run("check", "a\n x\n").code == 0


def test_ids_are_not_outliers(issues):
    values = [str(n) for n in range(1, 21)] + ["9000"]
    assert issues(column("user_id", values)) == set()
    assert issues(column("paid", values)) == {("outliers", "correct", "paid", 22)}


def test_near_duplicates_only_on_request(issues):
    text = "name,city\nBob,Pune\nbob,pune\n"
    assert issues(text) == set()
    assert issues(text, "--near") == {("duplicates", "you", "*", 3)}


def test_report_file(run, tmp_path):
    run("check", "a\n x\n", "-o", str(tmp_path / "r.json"))
    assert json.loads((tmp_path / "r.json").read_text())["issues"][0]["rule"] == "spaces"


def test_unknown_rule(run):
    result = run("check", "a\n1\n", "--only", "nope")
    assert result.code == 2 and "typos" in result.err


def test_long_codes_with_letters_are_ids(issues):
    codes = [f"20240104{n}" for n in range(86939, 86999, 3)]
    assert issues(column("collision_index", codes + ["202417H100324"])) == set()
    assert issues(column("quantity", NUMBERS + ["3x"])) == {("invalid", "correct", "quantity", 14)}
