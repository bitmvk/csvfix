"""Loading and saving CSV files without losing anything.

Uses Python's csv module rather than pandas.read_csv: pandas turns the first column into
an index when rows end with a comma, hides real line numbers, and renames repeated headers.
"""
from __future__ import annotations

import csv
import io
import os
import re
import sys
import tempfile
from dataclasses import dataclass
from typing import Iterator, List, Set, Tuple

DELIMITERS = (",", ";", "\t", "|")
SAMPLE_ROWS = 20                        # records looked at to choose the delimiter
csv.field_size_limit(2**31 - 1)         # the default rejects cells over 128 KB


class CsvFixError(Exception):
    """A problem to show the user as one line, without a traceback."""


@dataclass
class Table:
    """A CSV in memory. Every value is text; columns[c][r] is one cell."""
    headers: List[str]
    columns: List[List[str]]
    lines: List[int]                    # file line on which each row starts
    delimiter: str = ","
    encoding: str = "utf-8"
    newline: str = "\n"

    def rows(self) -> Iterator[Tuple[str, ...]]:
        return zip(*self.columns)

    def label(self, col: int) -> str:
        """The header, made unique if the file repeats it."""
        name = self.headers[col]
        return name if self.headers.count(name) == 1 else f"{name} (column {col + 1})"

    def drop_rows(self, drop: Set[int]) -> None:
        self.columns = [[v for row, v in enumerate(values) if row not in drop]
                        for values in self.columns]
        self.lines = [line for row, line in enumerate(self.lines) if row not in drop]


# ----------------------------------------------------------------- loading
def _records(text: str, delimiter: str) -> Iterator[Tuple[int, List[str]]]:
    """(line where the record starts, fields). A quoted field may span several lines."""
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter, strict=True)
    while True:
        start = reader.line_num + 1
        try:
            yield start, next(reader)
        except StopIteration:
            return
        except csv.Error as exc:
            raise CsvFixError(f"line {start}: {exc}") from exc


def _sample_widths(text: str, delimiter: str) -> Tuple[bool, List[int]]:
    """(parsed cleanly, field counts) for the first records, up to one that does not parse."""
    widths: List[int] = []
    try:
        for _, fields in _records(text, delimiter):
            if fields:
                widths.append(len(fields))
            if len(widths) == SAMPLE_ROWS:
                break
    except CsvFixError:
        return False, widths or [0]     # parse_csv reports it if this delimiter is chosen
    return True, widths or [0]


def detect_delimiter(text: str) -> str:
    """The delimiter that splits every sampled record into the same number (> 1) of fields.
    If none does, the one that splits the header into the most fields."""
    def score(delimiter: str) -> Tuple[bool, int]:
        clean, widths = _sample_widths(text, delimiter)
        return clean and len(set(widths)) == 1 and widths[0] > 1, widths[0]
    return max(DELIMITERS, key=score)   # ties go to the first one, the comma


def parse_csv(text: str, encoding: str = "utf-8") -> Table:
    delimiter = detect_delimiter(text)
    records = _records(text, delimiter)
    headers = next((fields for _, fields in records if fields), None)
    if headers is None:
        raise CsvFixError("the file is empty")
    width, rows, lines = len(headers), [], []
    for line, fields in records:
        if not fields and width > 1:
            continue                    # a blank line; with one column it is a blank value
        if any(fields[width:]):
            raise CsvFixError(f"line {line}: {len(fields)} fields, but the header has {width} "
                              "(extra comma or missing quotes?)")
        rows.append((fields + [""] * width)[:width])
        lines.append(line)
    columns = [list(values) for values in zip(*rows)] or [[] for _ in headers]
    newline = re.search(r"\r\n|\n|\r", re.sub(r'"[^"]*"', "", text[:65536]))  # not inside quotes
    return Table(headers, columns, lines, delimiter, encoding, newline[0] if newline else "\n")


def load_table(path: str) -> Table:
    """Read a file, or stdin for "-". Tries UTF-8, then Latin-1."""
    if path == "-":
        data = sys.stdin.buffer.read()
    else:
        with open(path, "rb") as f:
            data = f.read()
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        raise CsvFixError('this is a UTF-16 file; save it as "CSV UTF-8" and try again')
    encoding = "utf-8-sig" if data.startswith(b"\xef\xbb\xbf") else "utf-8"
    try:
        return parse_csv(data.decode(encoding), encoding)
    except UnicodeDecodeError:
        return parse_csv(data.decode("latin-1"), "latin-1")


# ------------------------------------------------------------------ saving
def check_output(output: str, source: str, force: bool) -> None:
    """Refuse a destination that would destroy data. Called before any work is done."""
    if os.path.exists(output) and (source == "-" or os.path.exists(source)):
        # Compares the files themselves, so links and `< file` are caught too.
        opened = os.fstat(0) if source == "-" else os.stat(source)
        if os.path.samestat(opened, os.stat(output)):
            raise CsvFixError("the output must not be the input file")
    if os.path.lexists(output) and not force:
        raise CsvFixError(f"{output} already exists (use --force to overwrite)")
    if not os.path.isdir(os.path.dirname(os.path.abspath(output))):
        raise CsvFixError(f"the folder for {output} does not exist")


def write_file(output: str, data: bytes) -> None:
    """Write to a temporary file, then rename, so a crash never leaves half a file."""
    handle, temporary = tempfile.mkstemp(prefix=".csvfix-", dir=os.path.dirname(os.path.abspath(output)))
    try:
        with os.fdopen(handle, "wb") as f:
            f.write(data)
        umask = os.umask(0)
        os.umask(umask)
        os.chmod(temporary, 0o666 & ~umask)   # mkstemp files are private by default
        os.replace(temporary, output)
    except BaseException:
        os.unlink(temporary)
        raise


def save_table(table: Table, output: str) -> None:
    """Write with the input's delimiter, encoding and line endings."""
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, delimiter=table.delimiter, lineterminator=table.newline)
    writer.writerow(table.headers)
    for row in table.rows():
        if row == ("",):
            buffer.write(table.newline)     # csv.writer would write "" in quotes
        else:
            writer.writerow(row)
    try:
        data = buffer.getvalue().encode(table.encoding)
    except UnicodeEncodeError as exc:
        raise CsvFixError(f"cannot write {exc.object[exc.start]!r} as {table.encoding}") from exc
    write_file(output, data)
