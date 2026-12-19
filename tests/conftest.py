import io
import json

import pytest

from csvfix.cli import main


class Terminal(io.StringIO):
    """Stands in for a person typing answers."""
    def isatty(self):
        return True


@pytest.fixture
def run(tmp_path, monkeypatch, capsys):
    """run("sanitize", "a,b\\n1,2\\n", "--only", "all") -> result with code, out, err, csv."""
    class Result:
        pass

    def _run(command, content, *options, answers=None):
        source, output = tmp_path / "in.csv", tmp_path / "out.csv"
        source.write_bytes(content if isinstance(content, bytes) else content.encode())
        output.unlink(missing_ok=True)
        monkeypatch.setattr("sys.stdin", io.StringIO() if answers is None
                            else Terminal("".join(a + "\n" for a in answers)))
        arguments = [command, str(source), *options]
        if command != "check" and "--dry-run" not in options:
            arguments += ["-o", str(output)]
        result = Result()
        result.code = main(arguments)
        result.out, result.err = capsys.readouterr()
        result.bytes = output.read_bytes() if output.exists() else None
        result.csv = result.bytes.decode(errors="replace") if result.bytes is not None else None
        return result
    return _run


@pytest.fixture
def issues(run):
    """issues(csv text) -> {(rule, handled_by, column, line)} reported by `check`."""
    def _issues(content, *options):
        report = json.loads(run("check", content, "--format", "json", *options).out)
        return {(i["rule"], i["handled_by"], i["column"], i["row"]) for i in report["issues"]}
    return _issues


def column(name, values):
    """A one-column CSV; values containing commas are quoted."""
    return "\n".join([name] + [f'"{v}"' if "," in v else v for v in values]) + "\n"
