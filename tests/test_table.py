"""Nothing may be lost or overwritten. Most of these failed in version 1."""
import os
import subprocess
import sys

import pytest

import csvfix.table
from csvfix.cli import main

SPACES = ("--only", "spaces")


def test_trailing_commas_do_not_shift_columns(run):
    result = run("sanitize", "id,age\n10,20,\n11, 21,\n", *SPACES)
    assert result.csv == "id,age\n10,20\n11,21\n"


def test_extra_value_is_an_error_naming_the_line(run):
    result = run("sanitize", 'a,b\n1,"x\ny"\n\n3,4,5\n', *SPACES)
    assert result.code == 2 and "line 5" in result.err and result.csv is None


def test_short_rows_are_padded(run):
    assert run("sanitize", "a,b\n1\n", *SPACES).csv == "a,b\n1,\n"


def test_row_numbers_are_file_lines(issues):
    found = issues('n,t\n1,"x\ny"\n\n2,z\nNA,w\n3,w\n4,w\n5,w\n')
    assert ("missing", "sanitize", "n", 6) in found


@pytest.mark.parametrize("text", [
    "a;b\n x;1,5\n", "a\tb\n x\t1\n", "a|b\n x|1\n", "a,a\r\n x,y\r\n", 'a;b\n x;"hello, you"\n'])
def test_delimiter_line_endings_and_headers_are_kept(run, text):
    assert run("sanitize", text, *SPACES).csv == text.replace(" x", "x").replace('"', "")


def test_encodings_are_kept(run):
    assert run("sanitize", "a,b\n x,café\n".encode("latin-1"), *SPACES).bytes == "a,b\nx,café\n".encode("latin-1")
    assert run("sanitize", "a,b\n x,café\n".encode("utf-8-sig"), *SPACES).bytes == "a,b\nx,café\n".encode("utf-8-sig")


def test_blank_values_in_a_one_column_file_are_rows(run):
    assert run("sanitize", "a\n x\n\ny\n", *SPACES).csv == "a\nx\n\ny\n"


@pytest.mark.parametrize("text", ["", "\n\n", 'a,b\n1,"never closed\n', 'a,b\n1,"x"y\n'])
def test_broken_files_give_an_error_not_a_traceback(run, text):
    result = run("check", text)
    assert result.code == 2 and "csvfix: error" in result.err


@pytest.mark.parametrize("link", [None, os.symlink, os.link])
def test_input_is_never_overwritten(tmp_path, link, capsys):
    source, output = tmp_path / "in.csv", tmp_path / "in.csv"
    source.write_text("a\n x\n")
    if link:
        output = tmp_path / "link.csv"
        link(source, output)
    assert main(["sanitize", str(source), "-o", str(output), "--force", *SPACES]) == 2
    assert main(["check", str(source), "-o", str(output), "--force"]) == 2
    assert source.read_text() == "a\n x\n"


def test_existing_output_needs_force(tmp_path, capsys):
    source, output = tmp_path / "in.csv", tmp_path / "out.csv"
    source.write_text("a\n x\n")
    output.write_text("keep")
    assert main(["sanitize", str(source), "-o", str(output), *SPACES]) == 2
    assert output.read_text() == "keep"
    assert main(["sanitize", str(source), "-o", str(output), "--force", *SPACES]) == 0
    assert output.read_text() == "a\nx\n"


def test_failed_write_leaves_nothing_behind(tmp_path, monkeypatch):
    def fail(*_):
        raise OSError("disk full")
    monkeypatch.setattr(csvfix.table.os, "replace", fail)
    with pytest.raises(OSError):
        csvfix.table.write_file(str(tmp_path / "out.csv"), b"data")
    assert list(tmp_path.iterdir()) == []


def test_delimiter_is_found_when_another_one_fails_to_parse(run):
    text = 'name;price, net\n"Asha";15\n"Ravi"; 25\n'
    assert run("sanitize", text, *SPACES).csv == 'name;price, net\nAsha;15\nRavi;25\n'


def test_input_is_not_overwritten_through_stdin(tmp_path):
    source = tmp_path / "in.csv"
    source.write_text("a\n x\n")
    with open(source) as stdin:
        result = subprocess.run([sys.executable, "-m", "csvfix", "sanitize", "-", "-o", str(source),
                                 "--force", *SPACES], stdin=stdin, capture_output=True)
    assert result.returncode == 2 and source.read_text() == "a\n x\n"


def test_utf16_is_refused(run):
    result = run("sanitize", "a,b\n1,2\n".encode("utf-16"), *SPACES)
    assert result.code == 2 and "UTF-16" in result.err and result.csv is None


def test_windows_characters_survive_trimming(run):
    assert run("sanitize", b"a,b\ncaf\xe9,Wait\x85\n x,y\n", *SPACES).bytes == b"a,b\ncaf\xe9,Wait\x85\nx,y\n"


def test_line_break_inside_a_header_does_not_change_line_endings(run):
    assert run("sanitize", '"a\nb",c\r\n1, 2\r\n', *SPACES).csv == '"a\nb",c\r\n1,2\r\n'
