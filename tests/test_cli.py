import json

import pytest

from csvfix.cli import main

CSV = "id,age,city\n" + "\n".join(f"{i},{20 + i},Pune" for i in range(1, 12)) + "\n12,abc,Pune\n"


@pytest.fixture
def csv_file(tmp_path):
    p = tmp_path / "data.csv"
    p.write_text(CSV)
    return p


def test_profile_text(csv_file, capsys):
    assert main(["profile", str(csv_file)]) == 0
    out = capsys.readouterr().out
    assert "type_clash" in out and "age" in out


def test_profile_strict_exit_code(csv_file):
    assert main(["profile", str(csv_file), "--strict"]) == 1


def test_profile_json_stdout(csv_file, capsys):
    main(["profile", str(csv_file), "--format", "json"])
    data = json.loads(capsys.readouterr().out)
    assert data["rows"] == 12 and data["issues"][0]["category"] == "type_clash"


def test_profile_missing_file_exit_2(capsys):
    assert main(["profile", "nope.csv"]) == 2
    assert "error" in capsys.readouterr().err


def test_fix_writes_new_file_and_keeps_input(csv_file, tmp_path):
    out = tmp_path / "clean.csv"
    assert main(["fix", str(csv_file), "-o", str(out)]) == 0
    assert csv_file.read_text() == CSV and "abc" not in out.read_text()


def test_fix_refuses_overwrite(csv_file, tmp_path):
    assert main(["fix", str(csv_file), "-o", str(csv_file)]) == 2
    existing = tmp_path / "x.csv"
    existing.write_text("keep")
    assert main(["fix", str(csv_file), "-o", str(existing)]) == 2
    assert existing.read_text() == "keep"
    assert main(["fix", str(csv_file), "-o", str(existing), "--force"]) == 0


def test_empty_file_exit_2(tmp_path):
    p = tmp_path / "empty.csv"
    p.write_text("")
    assert main(["profile", str(p)]) == 2


def test_semicolon_delimiter_and_latin1(tmp_path):
    p = tmp_path / "eu.csv"
    p.write_bytes("a;b\n1;café\n2;x\n".encode("latin-1"))
    assert main(["profile", str(p), "--format", "json"]) == 0
