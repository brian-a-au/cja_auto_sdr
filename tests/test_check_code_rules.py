"""Tests for scripts/check_code_rules.py.

Every rule has one bad snippet, taken from a real past bug where possible, and one good snippet that shows
the correct alternative. A rule without both fails ``test_every_rule_has_samples``.
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path
from textwrap import dedent
from typing import NamedTuple

import pytest
from scripts import check_code_rules
from scripts.check_code_rules import RULES, Module, check

ROOT = Path(__file__).resolve().parents[1]
DEPENDENCIES = frozenset({"pandas", "python-dotenv"})
RULE_CODES = {function.__name__: code for code, function in RULES.items()}


class Sample(NamedTuple):
    bad: str
    good: str
    path: str = "src/cja_auto_sdr/org/sample.py"


SAMPLES = {
    "raw_text_of_broad_exception": Sample(
        bad="def f(e: Exception):\n    return f'Failed to list data views: {e}'",
        good="def f(e: Exception):\n    return f'Failed to list data views: {error_text(e)} {e!r}'",
    ),
    "raw_sdk_call": Sample(
        bad="def f(cja):\n    return cja.getConnections(output='raw')",
        good="def f(cja):\n    return make_api_call_with_retry(cja.getConnections, output='raw')",
    ),
    "raw_file_write": Sample(
        bad="def f(path, text):\n    with open(path, 'w', encoding='utf-8') as f:\n        f.write(text)",
        good="def f(path, text):\n    write_text_atomic_compatible(path, text)\n    open(path, encoding='utf-8').read()",
    ),
    "narrow_json_handler": Sample(
        bad="try:\n    x = json.load(f)\nexcept (OSError, json.JSONDecodeError):\n    x = None",
        good="try:\n    x = json.load(f)\nexcept (OSError, ValueError):\n    x = None",
    ),
    "prompt_without_eof": Sample(
        bad="def f():\n    return input('Client ID: ')",
        good="def f():\n    try:\n        return input('Client ID: ')\n    except EOFError:\n        return None",
    ),
    "default_for_nullable_key": Sample(
        bad="def f(row):\n    return row.get('name', 'Unknown').strip()",
        good="def f(row):\n    return (row.get('name') or 'Unknown') + normalize_display_text(row.get('name', ''))",
    ),
    "truthiness_of_nullable_field": Sample(
        bad="""
            @dataclass
            class Snapshot:
                segments: list[str] | None = None

            def f(s):
                if s.segments is not None:
                    return any([s.segments])
        """,
        good="""
            @dataclass
            class Snapshot:
                segments: list[str] | None = None

            def f(s):
                if s.segments is not None:
                    return s.segments or []
        """,
    ),
    "isna_as_bool": Sample(
        bad="def f(x):\n    return '' if pd.isna(x) else str(x)",
        good="def f(x):\n    return '' if pd.api.types.is_scalar(x) and pd.isna(x) else str(x)",
    ),
    "dollar_with_match": Sample(
        bad="NAME = re.compile(r'[a-z]+$')\nok = NAME.match(text)",
        good="NAME = re.compile(r'[a-z]+')\nok = NAME.fullmatch(text)",
    ),
    "truncated_float": Sample(
        bad="def f(ratio):\n    return int(ratio * 100)",
        good="def f(ratio):\n    return round(ratio * 100)",
    ),
    "literal_option_token": Sample(
        bad="def f(argv):\n    return any(token == '--quiet' for token in argv)",
        good="def f(argv, known):\n    return is_option_specified('--quiet', argv, known)",
    ),
    "escape_by_hand": Sample(
        bad="def f(x):\n    return x.replace('<', '&lt;')",
        good="def f(x):\n    return html.escape(x).replace('a', 'b')",
    ),
    "silent_truncation": Sample(
        bad="def f(x):\n    return str(x)[:100]",
        good="def f(x):\n    return cut_text(str(x), 100) + str(x)[:10]",
    ),
    "unordered_iteration": Sample(
        bad="def f(rows):\n    return ', '.join({r.id for r in rows})",
        good="def f(rows):\n    return ', '.join(sorted({r.id for r in rows}))",
    ),
    "constant_condition": Sample(
        bad="def f(x):\n    return x if True else None",
        good="def f(x):\n    while True:\n        if x:\n            return x",
    ),
    "discarded_result": Sample(
        bad="def f(cmd):\n    subprocess.run(cmd)",
        good="def f(cmd):\n    subprocess.run(cmd, check=True)",
    ),
    "assignment_to_sys": Sample(
        bad="def f(stream):\n    sys.stdout = stream",
        good="def f(stream):\n    with contextlib.redirect_stdout(stream):\n        print()",
    ),
    "attribute_error_as_control_flow": Sample(
        bad="try:\n    x = client.fetch()\nexcept AttributeError:\n    x = None",
        good="fetch = getattr(client, 'fetch', None)\nx = fetch() if fetch else None",
    ),
    "exit_in_library": Sample(
        bad="def f():\n    sys.exit(1)",
        good="def f():\n    raise ConfigurationError('no config')",
    ),
    "pathlib_predicate": Sample(
        bad="def f(path):\n    return path.exists()",
        good="def f(path):\n    return os.path.exists(path)",
    ),
    "store_access_outside_lock": Sample(
        bad="""
            @contextmanager
            def _file_lock(path):
                yield

            def add(path, entry):
                data = _load_entries(path)
        """,
        good="""
            @contextmanager
            def _file_lock(path):
                yield

            def add(path, entry):
                with _file_lock(path):
                    data = _load_entries(path)
        """,
    ),
    "error_on_stdout": Sample(
        bad="def f(e):\n    print(ConsoleColors.error(f'ERROR: failed: {e}'))",
        good="def f(e):\n    print(ConsoleColors.error(f'ERROR: failed: {e}'), file=sys.stderr)",
    ),
    "duplicate_definition": Sample(
        bad="def helper(x):\n    def inner(y):\n        z = y * x\n        return z\n    return inner",
        good="def helper(x):\n    return other.helper(x)",
    ),
    "unresolved_import": Sample(
        bad="def f():\n    import pytz",
        good="def f():\n    import json\n    import pandas\n    from cja_auto_sdr.other import helper",
    ),
    "progress_without_tty_check": Sample(
        bad="def f(n):\n    print(f'\\r{n} done', end='')",
        good="def f(n):\n    if sys.stdout.isatty():\n        print(f'\\r{n} done', end='')",
    ),
    "number_from_environment": Sample(
        bad="LIMIT = int(os.environ.get('LIMIT', '5'))\nprint(LIMIT)",
        good="LIMIT = env_int('LIMIT', 5)\nprint(LIMIT)",
    ),
    "time_compared_as_text": Sample(
        bad="def f(row, cutoff):\n    limit = cutoff.isoformat()\n    return row['modified'] < limit",
        good="def f(row, cutoff):\n    return datetime.fromisoformat(row['modified']) < cutoff",
    ),
    "foreign_log_handlers": Sample(
        bad="def f(logger):\n    for handler in logger.handlers:\n        handler.flush()",
        good="def f(path):\n    flush_logging_handlers()\n    return FileHandler(path, encoding='utf-8')",
    ),
    "lock_in_signal_module": Sample(
        bad="stop = threading.Event()\nsignal.signal(signal.SIGINT, lambda *_: stop.set())",
        good="signal.signal(signal.SIGINT, handler)",
    ),
    "partial_severity_table": Sample(
        bad="QUALITY_SEVERITY_ORDER = ('HIGH', 'MEDIUM', 'LOW')\nprint({'HIGH': 1, 'LOW': 2}, QUALITY_SEVERITY_ORDER)",
        good="QUALITY_SEVERITY_ORDER = ('HIGH', 'LOW')\nprint({'HIGH': 1, 'LOW': 2}, QUALITY_SEVERITY_ORDER)",
    ),
    "unread_constant": Sample(
        bad="RETRYABLE_STATUS_CODES = {429, 503}",
        good="RETRYABLE_STATUS_CODES = {429, 503}\n\ndef f(status):\n    return status in RETRYABLE_STATUS_CODES",
    ),
    "git_without_pathspec": Sample(
        bad="def f():\n    run(['git', 'commit', '-m', 'x'])",
        good="def f(paths):\n    run(['git', 'commit', '-m', 'x', '--', *paths])",
    ),
    "literal_stdout_alias": Sample(
        bad="def f(args):\n    return args.output == '-'",
        good="def f(args):\n    return is_stdout_path(args.output)",
    ),
    "silent_empty_return": Sample(
        bad="def f(path):\n    try:\n        return read(path)\n    except OSError:\n        return {}",
        good="def f(path):\n    try:\n        return read(path)\n    except OSError as e:\n        log(e)\n        return {}",
    ),
    "secret_fragment": Sample(
        bad="def f(secret):\n    return secret[:4] + '****'",
        good="def f(secret):\n    return mask(secret)",
    ),
    "shared_folder_mode": Sample(
        bad="def f(path):\n    path.mkdir(parents=True, exist_ok=True)",
        good="def f(path):\n    make_private_dirs(path)",
        path="src/cja_auto_sdr/core/profiles.py",
    ),
    "pool_without_cancel": Sample(
        bad="def f():\n    with ThreadPoolExecutor(4) as pool:\n        pool.submit(work)",
        good="def f():\n    with cancel_on_error(ThreadPoolExecutor(4)) as pool:\n        pool.submit(work)",
    ),
    "unlink_of_lock_file": Sample(
        bad="def f(lock_path):\n    lock_path.unlink()",
        good="def f(tmp_path):\n    tmp_path.unlink()",
        path="src/cja_auto_sdr/core/locks/sample.py",
    ),
    "unknown_option": Sample(
        bad="parser.add_argument('--format')\nprint('Run: cja_auto_sdr --formats json')",
        good="parser.add_argument('--format')\nprint('Run: cja_auto_sdr --format json, or git diff --cached')",
    ),
    "blank_test_by_equality": Sample(
        bad="missing = df['description'] == ''",
        good="missing = _missing_description_mask(df)",
    ),
    "changed_module_setting": Sample(
        bad="LIMITS = {}\n\ndef f(n):\n    LIMITS['rows'] = n",
        good="def f(n):\n    limits = {}\n    limits['rows'] = n\n    return limits",
    ),
}

# A second module of the project, for the rules that compare modules.
OTHER = Module("src/cja_auto_sdr/other.py", "def helper(x):\n    y = x + 1\n    z = y * 2\n    return z")


def run(source: str, path: str = Sample._field_defaults["path"], codes: tuple[str, ...] = ()) -> list[str]:
    findings = check([Module(path, dedent(source)), OTHER], DEPENDENCIES, codes)
    return [f"{f.line} {f.code} {f.message}" for f in findings if f.path == path]


def test_every_rule_has_samples():
    """A rule counts only with a snippet that fires it and one that does not."""
    assert set(SAMPLES) == set(RULE_CODES)


@pytest.mark.parametrize("name", sorted(SAMPLES))
def test_bad_sample_is_found_and_good_sample_is_not(name):
    sample = SAMPLES[name]
    codes = (RULE_CODES.get(name, ""),)
    assert run(sample.bad, sample.path, codes), f"{name} misses its bad sample"
    assert run(sample.good, sample.path, codes) == []


def test_every_rule_explains_itself():
    """The docstring is what --list prints: the reason first, then the alternative."""
    for code, function in RULES.items():
        paragraphs = [p for p in (function.__doc__ or "").split("\n\n") if p.strip()]
        assert len(paragraphs) >= 2, f"{code} needs a docstring with the rule, the reason and the alternative"


def test_codes_have_no_gap():
    assert sorted(RULES) == [f"CJA{number:03d}" for number in range(1, len(RULES) + 1)]


class TestSuppression:
    CODE = RULE_CODES["escape_by_hand"]
    BAD = "x = y.replace('<', '&lt;')"

    def test_with_reason_on_the_line_or_above(self):
        assert run(f"{self.BAD}  # cja-rule: allow {self.CODE} plain text, not HTML") == []
        assert run(f"# cja-rule: allow {self.CODE} plain text, not HTML\n# more words\n{self.BAD}") == []

    def test_without_reason_is_an_error_and_does_not_suppress(self):
        found = run(f"{self.BAD}  # cja-rule: allow {self.CODE}")
        assert [line.split()[1] for line in found] == ["CJA000", self.CODE]

    def test_unknown_code_is_an_error(self):
        assert "CJA000" in run("x = 1  # cja-rule: allow CJA999 reason")[0]

    def test_unused_suppression_is_an_error(self):
        found = run(f"x = 1  # cja-rule: allow {self.CODE} no longer needed")
        assert len(found) == 1
        assert "does not fire here any more" in found[0]

    def test_other_code_is_not_suppressed(self):
        other = RULE_CODES["raw_file_write"]
        assert any(self.CODE in line for line in run(f"{self.BAD}  # cja-rule: allow {other} wrong code"))


class TestCommandLine:
    def test_exit_codes_and_line_format(self, tmp_path, capsys):
        bad = tmp_path / "bad.py"
        bad.write_text("x = y.replace('<', '&lt;')\n", encoding="utf-8")
        assert check_code_rules.main([str(bad)]) == 1
        assert capsys.readouterr().out.startswith(f"{bad}:1: {RULE_CODES['escape_by_hand']} ")
        bad.write_text("x = 1\n", encoding="utf-8")
        assert check_code_rules.main([str(bad)]) == 0

    def test_list_prints_every_rule(self, capsys):
        assert check_code_rules.main(["--list"]) == 0
        out = capsys.readouterr().out
        assert all(code in out for code in RULES)


def test_source_follows_the_rules(capsys):
    """The same check as the CI step, so a local test run finds a broken rule too."""
    code = check_code_rules.main([])
    out = capsys.readouterr().out
    assert code == 0, f"{out}\nRun 'uv run python scripts/check_code_rules.py --list' for the reason of each rule."


def test_every_rule_is_in_the_documented_table():
    lines = (ROOT / "CLAUDE.md").read_text(encoding="utf-8").splitlines()
    rows = [line for line in lines if line.startswith("| CJA")]
    assert rows == check_code_rules.table(), (
        "The table 'Code Rules' in CLAUDE.md is old. Replace its rows with the output of "
        "'uv run python scripts/check_code_rules.py --table'."
    )


class TestRuffGuards:
    """Ruff finds the rest. These settings carry the rules, so they must not disappear."""

    LINT = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["tool"]["ruff"]["lint"]
    GUARDS = re.compile(r"BLE|S11[02]$|TID251|PLW151[04]|RUF100|F811|F82[12]|F$|DTZ$|RET$|RET503|S$")

    def test_rules_from_past_bugs_stay_on(self):
        assert {"BLE001", "PLW1514", "DTZ", "F", "RET", "RUF", "S", "TID"} <= set(self.LINT["select"])
        assert self.LINT["flake8-bandit"]["check-typed-exception"] is True
        ignored = [code for code in self.LINT["ignore"] if self.GUARDS.match(code)]
        assert not ignored

    def test_source_has_no_file_wide_exemption(self):
        """An exception in src/ is one line with a reason, never a whole file."""
        exempt = {
            f"{pattern}: {code}"
            for pattern, codes in self.LINT["per-file-ignores"].items()
            if pattern.startswith("src/")
            for code in codes
            if self.GUARDS.match(code)
        }
        assert not exempt

    def test_every_banned_call_names_the_alternative(self):
        banned = self.LINT["flake8-tidy-imports"]["banned-api"]
        assert banned
        for name, entry in banned.items():
            assert any(word in entry["msg"] for word in ("Use ", "Give ", "Measure ")), name
