import pandas as pd
from csvfix import profile_df


def run(cols, near=False):
    return profile_df(pd.DataFrame(cols).astype(str), near)


def found(report):
    return {(i.category, i.column, i.row) for i in report.issues}


def test_missing_tokens():
    rep = run({"a": ["1", "NA", "", "-", "null", "2", "3", "4"]})
    assert {r for c, _, r in found(rep) if c == "missing"} == {3, 4, 5, 6}


def test_type_clash_and_inference():
    rep = run({"a": [str(i) for i in range(1, 10)] + ["abc"]})
    assert rep.columns[0].type == "int"
    assert ("type_clash", "a", 11) in found(rep)


def test_float_column():
    assert run({"a": ["1.5", "2", "3", "4", "5"]}).columns[0].type == "float"


def test_outlier_iqr():
    rep = run({"a": [str(i) for i in range(1, 21)] + ["500"]})
    assert {r for c, _, r in found(rep) if c == "outlier"} == {22}


def test_clean_uniform_data_has_no_issues():
    assert run({"a": [str(i) for i in range(1, 51)]}).issues == []


def test_too_few_values_for_outliers():
    assert not any(i.category == "outlier" for i in run({"a": ["1", "2", "3", "999"]}).issues)


def test_exact_duplicate():
    assert ("duplicate", "*", 4) in found(run({"a": ["1", "2", "1"], "b": ["x", "y", "x"]}))


def test_near_duplicate_only_with_flag():
    d = {"a": ["Bob", " bob"], "b": ["x", "x"]}
    assert not any(i.category == "near_duplicate" for i in run(d).issues)
    assert any(i.category == "near_duplicate" for i in run(d, near=True).issues)


def test_mixed_date_formats():
    dates = [f"2026-01-{d:02d}" for d in range(1, 11)] + ["15/01/2026"]
    rep = run({"d": dates})
    assert rep.columns[0].type == "date"
    assert ("date_format", "d", 12) in found(rep)


def test_ambiguous_dates_flagged_when_unresolvable():
    assert any(i.category == "date_ambiguous" for i in run({"d": ["03/04/2026", "05/06/2026", "01/02/2026"]}).issues)


def test_ambiguity_resolved_by_other_values():
    assert not any(i.category == "date_ambiguous" for i in run({"d": ["03/04/2026", "25/06/2026", "01/02/2026"]}).issues)


def test_impossible_date_is_a_clash():
    assert ("type_clash", "d", 11) in found(run({"d": ["2026-01-01"] * 9 + ["2026-02-31"]}))


def test_text_column_gets_no_type_issues():
    rep = run({"c": ["Pune", "Delhi", "Goa", "Agra"]})
    assert rep.columns[0].type == "text" and rep.issues == []


def test_all_missing_column():
    assert run({"a": ["NA", "", "-"]}).columns[0].type == "empty"
