import pytest

from conftest import column

CITY = ["Hyderabad"] * 30
DATES = column("d", ["03/04/2026", "25/06/2026", "01/02/2026"])


def test_rules_are_opt_in(run):
    result = run("correct", "a\n1\n", answers=[])
    assert result.code == 2 and "typos" in result.err and result.csv is None


def test_needs_a_terminal_or_yes(run):
    result = run("correct", "a\n1\n", "--only", "all")
    assert result.code == 2 and "--yes" in result.err and result.csv is None


def test_typo_question_shows_change_lines_and_reason(run):
    result = run("correct", column("city", CITY + ["Hyderbad", "Hyderbad"]), "--only", "typos", answers=["y"])
    assert result.csv == column("city", CITY + ["Hyderabad"] * 2)
    for text in ("typos · city · 2 rows", '"Hyderbad" → "Hyderabad"', "lines 32, 33", "used 30 times"):
        assert text in result.out


def test_no_keeps_the_value(run):
    text = column("city", CITY + ["Hyderbad"])
    result = run("correct", text, "--only", "typos", answers=["what?", "n"])
    assert result.csv == text and "1 skipped" in result.out


def test_all_answers_for_one_column_only(run):
    rows = ["city,team"] + ["Hyderabad,Finance"] * 30 + ["Hyderbad,Finance", "Hyderabd,Finanse"]
    result = run("correct", "\n".join(rows) + "\n", "--only", "typos", answers=["a", "n"])
    assert result.csv.endswith("Hyderabad,Finance\nHyderabad,Finanse\n")


@pytest.mark.parametrize("answers", [["q"], []])
def test_quit_or_end_of_input_writes_nothing(run, answers):
    result = run("correct", column("city", CITY + ["Hyderbad"]), "--only", "typos", answers=answers)
    assert result.code == 2 and result.csv is None


@pytest.mark.parametrize("word", ["Hyderabad1", "Pune", "Hydrbad"])
def test_not_typos(run, word):  # digits, unrelated, two letters missing
    text = column("city", CITY + [word])
    assert run("correct", text, "--only", "typos", "--yes").csv == text


def test_typo_with_two_candidates_is_left_alone(run):
    text = column("w", ["abcdf"] * 20 + ["abcdg"] * 20 + ["abcde"])
    assert run("correct", text, "--only", "typos", "--yes").csv == text


@pytest.mark.parametrize("answer, first", [("d", "2026-04-03"), ("m", "2026-03-04"), ("n", "03/04/2026")])
def test_ambiguous_dates_ask_once_per_column(run, answer, first):
    result = run("correct", DATES, "--only", "dates", answers=[answer])
    assert result.csv.splitlines()[1:3] == [first, "25/06/2026"]
    assert result.out.count("why:") == 1 and "suggests d" in result.out


def test_yes_uses_the_hint_and_skips_without_one(run):
    assert run("correct", DATES, "--only", "dates", "--yes").csv.splitlines()[1] == "2026-04-03"
    no_hint = column("d", ["03/04/2026", "01/02/2026"])
    result = run("correct", no_hint, "--only", "dates", "--yes")
    assert result.csv == no_hint and "2 skipped" in result.out


def test_ambiguous_numbers(run):
    text = column("n", ["1,200", "5", "6", "7"])
    assert run("correct", text, "--only", "numbers", answers=["t"]).csv.splitlines()[1] == "1200"
    assert run("correct", text, "--only", "numbers", answers=["d"]).csv.splitlines()[1] == "1.200"


def test_does_not_sanitize_unless_asked(run):
    text = column("n", [" 1,200,000", "NA", "abc", "5", "6", "7", "8", "9", "5", "6"])
    plain = run("correct", text, "--only", "invalid", "--yes").csv.splitlines()
    assert plain[1:4] == ['" 1,200,000"', "NA", ""]
    both = run("correct", text, "--only", "invalid", "--sanitize", "--yes").csv.splitlines()
    assert both[1:4] == ["1200000", "", ""]


def test_duplicates_are_one_question(run):
    result = run("correct", "a,b\n1,x\n2,y\n1,x\n2,y\n", "--only", "duplicates", answers=["y"])
    assert result.csv == "a,b\n1,x\n2,y\n"


def test_blanking_does_not_create_duplicates(run):
    values = ["bad", "worse"] + [str(n) for n in (3, 9, 4, 8, 2, 7, 11, 5, 6, 1)]
    assert len(run("correct", column("n", values), "--only", "all", "--skip", "fill", "--yes").csv.splitlines()) == 13


def test_fill_keeps_precision_and_whole_numbers(run):
    assert run("correct", "a,n\nx,1234569.4\nx,1234569.5\nx,1234569.6\nx,\n",
               "--only", "fill", "--yes").csv.endswith("x,1234569.5\n")
    assert run("correct", "a,n\nx,20\nx,31\nx,\n", "--only", "fill", "--yes").csv.endswith("x,20\n")


def test_fill_never_invents_ids_or_names(run):
    text = "id,name\n1,Asha\n,Ravi\n3,\n"
    assert run("correct", text, "--only", "fill", "--yes").csv == text


def test_outliers_are_blanked_only_when_chosen(run):
    text = column("n", [str(n) for n in (5, 9, 4, 8, 6, 7, 5, 6, 8, 900)])
    assert run("correct", text, "--only", "outliers", answers=["n"]).csv == text
    assert run("correct", text, "--only", "outliers", answers=["y"]).csv.endswith("8\n\n")


def test_a_space_is_not_reported_as_a_typo(issues):
    assert issues(column("city", CITY + ["Hyderabad "]), "--skip", "duplicates") == {("spaces", "sanitize", "city", 32)}


def test_removed_values_are_never_replaced_by_made_up_ones(run):
    result = run("correct", "name,allergy\na,None\nb,Peanut\nc,Peanut\nd,\n", "--only", "all", "--yes")
    assert result.csv == "name,allergy\na,\nb,Peanut\nc,Peanut\nd,Peanut\n"


def test_unusual_ids_are_kept(run):
    text = "customer_id,x\n100,a\n105,b\n109,c\n112,d\nA117,e\n"
    assert run("correct", text, "--only", "invalid,fill,outliers", "--yes").csv == text


def test_sanitizing_first_does_not_flip_the_comma_hint(run):
    text = "kg;n\n12,5;a\n3,75;b\n1,234;c\n8,5;d\n"
    result = run("correct", text, "--only", "numbers", "--sanitize", "--yes")
    assert "\n1,234;c\n" in result.csv and "1 skipped" in result.out
