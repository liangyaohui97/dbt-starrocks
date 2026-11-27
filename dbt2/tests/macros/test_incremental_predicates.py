"""Golden tests for StarRocks incremental_predicates macro rendering."""

from pathlib import Path

import pytest


minijinja = pytest.importorskip("minijinja")

PACKAGE_ROOT = Path(__file__).resolve().parents[2] / "macros" / "dbt-starrocks"
STRATEGY_PATH = PACKAGE_ROOT / "macros/materializations/models/incremental_strategy.sql"


class _Exceptions:
    @staticmethod
    def raise_compiler_error(message):
        raise RuntimeError(message)


class _Adapter:
    def __init__(self, before_340=False):
        self.before_340 = before_340

    def is_before_version(self, _version):
        return self.before_340


class _Column:
    def __init__(self, name):
        self.name = name


def _normalize(sql):
    return " ".join(sql.split())


def _environment(before_340=False):
    env = minijinja.Environment(pycompat=True)
    env.add_global("get_quoted_csv", lambda names: ", ".join(f"`{n}`" for n in names))
    env.add_global("exceptions", _Exceptions())
    env.add_global("adapter", _Adapter(before_340=before_340))
    env.add_template("strategy.sql", STRATEGY_PATH.read_text(encoding="utf-8"))
    return env


def test_filtered_insert_into_with_and_without_predicates():
    env = _environment()
    cols = [_Column("id"), _Column("amount")]

    no_pred = env.render_str(
        "{% from 'strategy.sql' import starrocks__get_filtered_insert_into_sql %}"
        "{{ starrocks__get_filtered_insert_into_sql(t, s, cols, []) }}",
        t="`db`.`target`",
        s="`db`.`tmp`",
        cols=cols,
    )
    assert _normalize(no_pred) == (
        "insert into `db`.`target` (`id`, `amount`) "
        "( select `id`, `amount` from `db`.`tmp` as DBT_INTERNAL_SOURCE )"
    )

    with_preds = env.render_str(
        "{% from 'strategy.sql' import starrocks__get_filtered_insert_into_sql %}"
        "{{ starrocks__get_filtered_insert_into_sql(t, s, cols, preds) }}",
        t="`db`.`target`",
        s="`db`.`tmp`",
        cols=cols,
        preds=["amount > 0", "DBT_INTERNAL_SOURCE.id >= 10"],
    )
    assert _normalize(with_preds) == (
        "insert into `db`.`target` (`id`, `amount`) "
        "( select `id`, `amount` from `db`.`tmp` as DBT_INTERNAL_SOURCE "
        "where (amount > 0) and (DBT_INTERNAL_SOURCE.id >= 10) )"
    )


def test_overwrite_sql_with_predicates_and_dynamic_flag():
    env = _environment()
    cols = [_Column("id"), _Column("dt")]

    sql = env.render_str(
        "{% from 'strategy.sql' import starrocks__get_overwrite_sql %}"
        "{{ starrocks__get_overwrite_sql(t, s, cols, true, preds) }}",
        t="`db`.`target`",
        s="`db`.`tmp`",
        cols=cols,
        preds=["dt >= '2026-01-01'"],
    )
    assert _normalize(sql) == (
        "insert /*+SET_VAR(dynamic_overwrite = TRUE)*/ overwrite `db`.`target` (`id`, `dt`) "
        "( select `id`, `dt` from `db`.`tmp` as DBT_INTERNAL_SOURCE "
        "where (dt >= '2026-01-01') )"
    )


def test_normalize_predicates_rejects_dbt_internal_dest():
    env = _environment()
    env.add_global("return", lambda v: v)
    with pytest.raises(RuntimeError, match="DBT_INTERNAL_DEST"):
        env.render_str(
            "{% from 'strategy.sql' import starrocks__normalize_incremental_predicates %}"
            "{{ starrocks__normalize_incremental_predicates('merge', arg_dict) }}",
            arg_dict={"incremental_predicates": ["DBT_INTERNAL_DEST.id > 0"]},
        )
