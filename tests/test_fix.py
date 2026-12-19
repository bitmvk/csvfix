import pandas as pd
from csvfix import clean_df, profile_df


def clean(cols, **kw):
    df = pd.DataFrame(cols).astype(str)
    return clean_df(df, profile_df(df), **kw)


def test_standardizes_missing_and_blanks_invalid():
    out, log = clean({"a": ["1", "NA", "3", "oops", "5", "6", "7", "8", "9", "10"]})
    assert out["a"].tolist()[1] == "" and out["a"].tolist()[3] == ""
    assert log.missing_standardized == 1 and log.invalid_blanked == 1


def test_drops_exact_duplicates():
    out, log = clean({"a": ["1", "2", "1"], "b": ["x", "y", "x"]})
    assert len(out) == 2 and log.duplicates_dropped == 1


def test_dates_to_iso_and_unambiguous_conversion():
    out, log = clean({"d": [f"2026-01-{d:02d}" for d in range(1, 11)] + ["15/01/2026", "12-Mar-26"]})
    assert out["d"].tolist()[-2:] == ["2026-01-15", "2026-03-12"]
    assert log.dates_converted == 2


def test_ambiguous_dates_left_alone_unless_told():
    cols = {"d": [f"2026-01-{d:02d}" for d in range(1, 11)] + ["03/04/2026"]}
    out, log = clean(cols)
    assert out["d"].iloc[-1] == "03/04/2026" and log.dates_skipped_ambiguous == 1
    assert clean(cols, dayfirst=True)[0]["d"].iloc[-1] == "2026-04-03"
    assert clean(cols, dayfirst=False)[0]["d"].iloc[-1] == "2026-03-04"


def test_outliers_are_never_changed():
    out, _ = clean({"a": [str(i) for i in range(1, 21)] + ["500"]})
    assert out["a"].iloc[-1] == "500"


def test_impute_uses_median_and_mode():
    out, log = clean({"n": ["1", "2", "3", "NA", "5", "6", "7", "8"],
                      "c": ["x", "x", "y", "x", "NA", "y", "x", "y"]}, impute=True)
    assert out["n"].iloc[3] == "5" and out["c"].iloc[4] == "x" and log.values_imputed == 2


def test_input_dataframe_untouched():
    df = pd.DataFrame({"a": ["NA", "1"]}).astype(str)
    clean_df(df, profile_df(df))
    assert df["a"].tolist() == ["NA", "1"]


def test_blanking_does_not_cause_false_dedup():
    out, log = clean({"a": ["1", "oops", "3", "bad", "5", "6", "7", "8", "9", "10"]})
    assert len(out) == 10 and log.duplicates_dropped == 0
