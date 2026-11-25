"""Golden tests for the adapter's non-bind seed loader.

Requires the optional test dependency `minijinja`. The tests render the real
macro file; they do not reimplement escaping or batching in Python.
"""

from datetime import date, datetime
from pathlib import Path

import pytest


minijinja = pytest.importorskip("minijinja")

PACKAGE_ROOT = Path(__file__).resolve().parents[2] / "macros" / "dbt-starrocks"
SEEDS_PATH = PACKAGE_ROOT / "macros/materializations/seeds.sql"


class _Adapter:
    def __init__(self):
        self.queries = []

    def add_query(self, sql, **kwargs):
        self.queries.append((sql, kwargs))


class _Relation:
    def render(self):
        return "`db`.`seed`"


class _QueryResult:
    def __init__(self, rows):
        self.rows = rows

    def __getitem__(self, index):
        return self.rows[index]


class _DecimalLike:
    def __str__(self):
        return "1.20"


class _Exceptions:
    @staticmethod
    def raise_compiler_error(message):
        raise RuntimeError(message)


def _environment(sql_mode=""):
    env = minijinja.Environment(pycompat=True)
    adapter = _Adapter()
    env.add_global("return", lambda value: value)
    env.add_global("run_query", lambda sql: _QueryResult([[sql_mode]]))
    env.add_global(
        "get_seed_column_quoted_csv",
        lambda model, names: ", ".join(f"`{name}`" for name in names),
    )
    env.add_global("get_batch_size", lambda: 2)
    env.add_global("exceptions", _Exceptions())
    env.add_global("adapter", adapter)
    env.add_global("this", _Relation())
    env.add_template("starrocks_seeds.sql", SEEDS_PATH.read_text(encoding="utf-8"))
    return env, adapter


def _literal(env, value):
    return env.render_str(
        "{% from 'starrocks_seeds.sql' import starrocks__seed_literal %}"
        "{{ starrocks__seed_literal(value) }}",
        value=value,
    )


@pytest.mark.parametrize(
    "value,expected",
    [
        (None, "NULL"),
        (True, "TRUE"),
        (False, "FALSE"),
        (0, "0"),
        (42, "42"),
        (-7, "-7"),
        (1.25, "1.25"),
        ("", "''"),
        ("plain", "'plain'"),
        ("O'Reilly", "'O''Reilly'"),
        ("a\\b", "'a\\\\b'"),
        ("a\\'b", "'a\\\\''b'"),
        ("a\nb", "'a\\nb'"),
        ("a\tb", "'a\\tb'"),
        ("a\rb", "'a\\rb'"),
        ("a\0b", "'a\\0b'"),
        ("a\x1ab", "'a\\Zb'"),
        ("café", "'café'"),
        (date(2026, 11, 25), "'2026-11-25'"),
        (datetime(2026, 11, 25, 12, 34, 56), "'2026-11-25 12:34:56'"),
        (_DecimalLike(), "'1.20'"),
    ],
)
def test_seed_literal_golden_values(value, expected):
    env, _ = _environment()
    assert _literal(env, value) == expected


def test_seed_batches_are_literal_inserts_and_return_first_batch():
    env, adapter = _environment()
    rows = [
        [1, "one"],
        [2, None],
        [3, "O'Reilly"],
        [4, "a\\b"],
        [5, True],
    ]
    rendered = env.render_str(
        "{% from 'starrocks_seeds.sql' import starrocks__load_csv_rows %}"
        "{{ starrocks__load_csv_rows(model, table) }}",
        model={"config": {}},
        table={"rows": rows, "column_names": ["id", "note"]},
    )
    expected = [
        "insert into `db`.`seed` (`id`, `note`) values\n"
        "      (1, 'one'),\n"
        "      (2, NULL)",
        "insert into `db`.`seed` (`id`, `note`) values\n"
        "      (3, 'O''Reilly'),\n"
        "      (4, 'a\\\\b')",
        "insert into `db`.`seed` (`id`, `note`) values\n"
        "      (5, TRUE)",
    ]
    assert adapter.queries == [(sql, {"abridge_sql_log": True}) for sql in expected]
    assert rendered == expected[0]
    assert all("?" not in sql for sql, _ in adapter.queries)
    assert all(";" not in sql for sql, _ in adapter.queries)


def test_empty_seed_emits_no_insert():
    env, adapter = _environment()
    rendered = env.render_str(
        "{% from 'starrocks_seeds.sql' import starrocks__load_csv_rows %}"
        "{{ starrocks__load_csv_rows(model, table) }}",
        model={"config": {}},
        table={"rows": [], "column_names": ["id"]},
    )
    assert rendered == ""
    assert adapter.queries == []


def test_default_seed_batch_size_is_bounded():
    env, _ = _environment()
    rendered = env.render_str(
        "{% from 'starrocks_seeds.sql' import starrocks__get_batch_size %}"
        "{{ starrocks__get_batch_size() }}"
    )
    assert rendered == "1000"


def test_no_backslash_escapes_mode_is_refused():
    env, adapter = _environment(sql_mode="NO_BACKSLASH_ESCAPES")
    with pytest.raises(Exception, match="NO_BACKSLASH_ESCAPES"):
        env.render_str(
            "{% from 'starrocks_seeds.sql' import starrocks__load_csv_rows %}"
            "{{ starrocks__load_csv_rows(model, table) }}",
            model={"config": {}},
            table={"rows": [[1]], "column_names": ["id"]},
        )
    assert adapter.queries == []
