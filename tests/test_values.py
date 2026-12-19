"""The core promise: what can one value mean?"""
import pytest

from csvfix.values import parse_date, parse_number


@pytest.mark.parametrize("text", ["5", "-5", "007", "1.50", "1e5", ".5", "1.234"])
def test_plain_numbers_are_left_alone(text):
    assert parse_number(text).kind == "plain"


@pytest.mark.parametrize("text, plain", [
    ("1,200,000", "1200000"), ("1,200.50", "1200.50"), ("12,34,567", "1234567"), ("-1,200,000", "-1200000"),
    ("1.234,56", "1234.56"), ("1.234.567", "1234567"), ("12,5", "12.5"), ("0,123", "0.123")])
def test_numbers_with_one_reading(text, plain):
    reading = parse_number(text)
    assert (reading.kind, reading.options) == ("clear", {"y": plain})


def test_one_comma_and_three_digits_has_two_readings():
    reading = parse_number("1,200")
    assert (reading.kind, reading.options) == ("choice", {"t": "1200", "d": "1.200"})


@pytest.mark.parametrize("text, plain", [
    ("₹3400", "3400"), ("$1,200.50", "1200.50"), ("-$5", "-5"), ("20 €", "20"), ("45%", "45"), ("(500)", "-500")])
def test_numbers_that_lose_something_are_guesses(text, plain):
    reading = parse_number(text)
    assert (reading.kind, reading.options) == ("guess", {"y": plain})


def test_currency_around_an_ambiguous_number_stays_a_choice():
    assert parse_number("₹3,400").options == {"t": "3400", "d": "3.400"}


@pytest.mark.parametrize("text", ["abc", "", "1,2,3", "$", "%", "()", "12-5", "inf", "(-5)", "($-5)", "((5))"])
def test_not_numbers(text):
    assert parse_number(text).kind == "invalid"


@pytest.mark.parametrize("text", ["2026-03-12", "2026", "2026-03", "2026-03-12 10:30", "2026-03-12T10:30:00Z",
                                  "04/01/2020 03:09", "25-Jun-2018 9:15 PM"])
def test_iso_and_partial_dates_are_left_alone(text):
    assert parse_date(text).kind == "plain"


@pytest.mark.parametrize("text, iso", [
    ("25/06/2026", "2026-06-25"), ("06/25/2026", "2026-06-25"), ("05/05/2026", "2026-05-05"),
    ("2026/3/1", "2026-03-01"), ("12-Mar-2026", "2026-03-12"), ("March 12, 2026", "2026-03-12")])
def test_dates_with_one_reading(text, iso):
    reading = parse_date(text)
    assert (reading.kind, reading.options) == ("clear", {"y": iso})


def test_day_month_order_is_a_choice():
    assert parse_date("03/04/2026").options == {"d": "2026-04-03", "m": "2026-03-04"}


def test_two_digit_year_is_a_guess():
    assert parse_date("12-Mar-26").options == {"y": "2026-03-12"}
    assert parse_date("12-Mar-26").kind == "guess"
    assert parse_date("01-Jan-69").options == {"y": "1969-01-01"}


@pytest.mark.parametrize("text", ["2026-02-31", "31/02/2026", "13/13/2026", "12-Foo-2026", "hello", "1.2.10", "2026-02-31 10:30",
                                  "31/02/2026 10:30", "hello 10:30"])
def test_impossible_dates(text):
    assert parse_date(text).kind == "invalid"
