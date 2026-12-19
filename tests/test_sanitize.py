from conftest import column


def test_rules_are_opt_in(run):
    result = run("sanitize", "a\n x\n")
    assert result.code == 2 and result.csv is None
    assert all(rule in result.err for rule in ("spaces", "missing", "numbers", "dates"))


def test_judgement_rules_are_not_available(run):
    assert run("sanitize", "a\n x\n", "--only", "typos").code == 2


def test_certain_changes_are_made_and_the_rest_is_untouched(run):
    values = ["1,200,000", "1,200.50", "N/A", "007", "1.50", "1,200", "$5", "45%", "(5)", "abc"] + ["5"] * 5
    result = run("sanitize", column("n", values), "--only", "all")
    assert result.csv == column("n", ["1200000", "1200.50", "", "007", "1.50", "1,200", "$5", "45%", "(5)", "abc"] + ["5"] * 5)


def test_dates(run):
    values = ["25/06/2026", "03/04/2026", "12-Mar-26", "2026", "2026-03", "12-Mar-2026"]
    result = run("sanitize", column("d", values), "--only", "dates")
    assert result.csv == column("d", ["2026-06-25", "03/04/2026", "12-Mar-26", "2026", "2026-03", "2026-03-12"])


def test_missing_word_is_kept_in_text_columns(run):
    text = "n,t\nNA,NA\n1,x\n2,y\n"
    assert run("sanitize", text, "--only", "missing").csv == "n,t\n,NA\n1,x\n2,y\n"


def test_only_and_skip(run):
    text = column("n", [" 1,200,000", "5"])
    assert run("sanitize", text, "--only", "spaces").csv == column("n", ["1,200,000", "5"])
    assert run("sanitize", text, "--only", "all", "--skip", "spaces").csv == "n\n 1200000\n5\n"


def test_running_twice_changes_nothing_more(run):
    once = run("sanitize", column("n", [" 1,200,000", "N/A", "12,5", "3"]), "--only", "all").csv
    assert run("sanitize", once, "--only", "all").csv == once
