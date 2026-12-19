"""Two optional files: the log of every change, and saved answers to reuse next time."""
from __future__ import annotations

import csv
import io
import json
from typing import Dict, List, Tuple

from .table import CsvFixError, write_file

LOG_HEADER = ("line", "column", "command", "rule", "before", "after", "why")

# (rule, column, change) -> answer letter, e.g. ("typos", "city", "Hyderbad → Hyderabad") -> "y"
Question = Tuple[str, str, str]
Answers = Dict[Question, str]


def save_log(path: str, changes: List[tuple]) -> None:
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(LOG_HEADER)
    writer.writerows(changes)
    write_file(path, buffer.getvalue().encode())


def load_answers(path: str) -> Answers:
    with open(path, encoding="utf-8") as f:
        try:
            return {(str(a["rule"]), str(a["column"]), str(a["change"])): str(a["answer"])
                    for a in json.load(f)["answers"]}
        except (ValueError, KeyError, TypeError) as exc:
            raise CsvFixError(f"{path} is not an answers file made by --save-answers") from exc


def save_answers(path: str, answers: Answers) -> None:
    entries = [{"rule": rule, "column": column, "change": change, "answer": answer}
               for (rule, column, change), answer in answers.items()]
    write_file(path, (json.dumps({"answers": entries}, indent=2, ensure_ascii=False) + "\n").encode())
