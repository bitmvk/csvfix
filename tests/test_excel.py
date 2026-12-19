"""Damage done by opening and saving a CSV in Excel."""
import pytest

import csvfix.rules
from conftest import column
from csvfix.table import Table
from csvfix.values import excel_day


def test_day_numbers():
    assert excel_day("46188") == "2026-06-15"
    assert excel_day("12345") is None and excel_day("4618") is None


def test_day_number_in_a_date_column_becomes_a_date(run, issues):
    text = column("d", ["2026-06-14"] * 9 + ["46188"])
    assert issues(text, "--skip", "duplicates") == {("excel", "correct", "d", 11)}
    assert run("correct", text, "--only", "excel", answers=["y"]).csv.endswith("2026-06-15\n")
    assert run("correct", text, "--only", "invalid", "--yes").csv == text


def test_lost_leading_zeros(run):
    codes = ["0412", "0087", "1290", "0331", "0412", "0087", "1290", "0331", "0555", "412"]
    result = run("correct", column("store", codes), "--only", "excel", "--yes")
    assert result.csv == column("store", codes[:-1] + ["0412"])


def test_numbers_without_leading_zeros_are_not_padded(issues):
    assert issues(column("n", ["1200", "1350", "1480", "1500", "1600", "412"])) == set()


def test_rounded_long_number_is_reported_but_never_changed(run, issues):
    text = column("barcode", ["8901234567890", "8901234567906", "8901234561110", "8901234999999"] * 3 + ["8.90123E+12"])
    assert issues(text, "--skip", "duplicates") == {("excel", "you", "barcode", 14)}
    assert run("correct", text, "--only", "excel,outliers,invalid", "--yes").csv == text


def test_ordinary_scientific_numbers_are_fine(issues):
    assert issues(column("mass", ["1.5E+12", "2.5E+12", "3.1E+11", "4.75"])) == set()


@pytest.mark.parametrize("rows, warned", [(65_535, True), (65_534, False)])
def test_file_cut_off_at_the_excel_row_limit(rows, warned):
    table = Table(["n"], [["x"] * rows], list(range(2, rows + 2)))
    assert bool(csvfix.rules.find(table, "excel", {}, csvfix.rules.ROW_RULES)) == warned
