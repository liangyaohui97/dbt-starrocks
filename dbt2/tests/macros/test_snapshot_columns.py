"""Golden tests for repeated snapshots with partial metadata column names.

Core v2 allows snapshot_table_column_names to be a partial mapping. The adapter
must fill every metadata column name it uses instead of treating a non-empty
partial mapping as complete.
"""

from pathlib import Path
import re

import pytest


minijinja = pytest.importorskip("minijinja")

PACKAGE_ROOT = Path(__file__).resolve().parents[2] / "macros" / "dbt-starrocks"
SNAPSHOT_PATH = PACKAGE_ROOT / "macros/materializations/snapshot/snapshot.sql"

DEFAULT_COLUMNS = {
    "dbt_scd_id": "dbt_scd_id",
    "dbt_change_type": "dbt_change_type",
    "dbt_valid_to": "dbt_valid_to",
    "dbt_valid_from": "dbt_valid_from",
    "dbt_updated_at": "dbt_updated_at",
    "dbt_is_deleted": "dbt_is_deleted",
}


class _Exceptions:
    @staticmethod
    def raise_compiler_error(message):
        raise RuntimeError(message)


class _Config:
    def __init__(self, values):
        self.values = values

    def get(self, key, default=None):
        return self.values.get(key, default)


def _merged_columns(config):
    configured = config.get("snapshot_table_column_names") or {}
    return {
        key: configured.get(key) or default
        for key, default in DEFAULT_COLUMNS.items()
    }


def _environment(configured, column_names=None):
    env = minijinja.Environment(pycompat=True)
    env.add_global("return", lambda value: value)
    env.add_global("config", _Config({"snapshot_table_column_names": configured}))
    env.add_global("get_snapshot_table_column_names", lambda: dict(DEFAULT_COLUMNS))
    env.add_global("get_columns_in_query", lambda sql: list(column_names or ["id", "dbt_scd_id", "name"]))
    env.add_global("get_quoted_csv", lambda names: ", ".join(f"`{name}`" for name in names))
    env.add_global("exceptions", _Exceptions())
    # Python MiniJinja has no dbt-style control-flow return. The helper's
    # source fallback is covered by test_macro_package.py; here provide the same
    # resolver as a callable so the real UPDATE/INSERT macros can be rendered.
    env.add_global("starrocks__snapshot_columns", lambda: _merged_columns(env.globals["config"]))
    text = SNAPSHOT_PATH.read_text(encoding="utf-8")
    text = re.sub(
        r"\{%-?\s*macro\s+starrocks__snapshot_columns\(\).*?\{%-?\s*endmacro\s*-?%\}",
        "",
        text,
        flags=re.DOTALL,
    )
    text = re.sub(
        r"\{%-?\s*materialization\s+(\w+)\s*,[^%]*-?%\}",
        lambda match: "{% macro __materialization_" + match.group(1) + "() %}",
        text,
        flags=re.DOTALL,
    )
    text = re.sub(r"\{%-?\s*endmaterialization\s*-?%\}", "{% endmacro %}", text)
    env.add_template("starrocks_snapshot.sql", text)
    return env


def _render(env, macro):
    return env.render_str(
        "{% from 'starrocks_snapshot.sql' import " + macro + " %}"
        "{{ " + macro + "(target, source, insert_cols) }}",
        target="`db`.`target`",
        source="`db`.`tmp`",
        insert_cols=["`id`", "`name`"],
    )


def _normalize(sql):
    return " ".join(sql.split())


@pytest.mark.parametrize(
    "configured",
    [
        {"dbt_scd_id": "custom_scd"},
        {"dbt_valid_to": "custom_valid_to"},
    ],
)
def test_partial_snapshot_columns_render_primary_key_upsert_sql(configured):
    env = _environment(configured)
    sql = _render(env, "starrocks__snapshot_merge_sql_update")
    assert _normalize(sql) == (
        "insert into `db`.`target` (`id`, `name`) "
        "select DBT_INTERNAL_SOURCE.`id`,DBT_INTERNAL_SOURCE.`name` "
        "from `db`.`tmp` as DBT_INTERNAL_SOURCE "
        "where DBT_INTERNAL_SOURCE.dbt_change_type in ('update', 'delete')"
    )
    assert ", ," not in sql
    assert "DBT_INTERNAL_SOURCE. " not in sql
    assert not re.search(r"(?m)^\s*update\b|\bjoin\b|\bfrom\s*\(", sql, flags=re.IGNORECASE)



@pytest.mark.parametrize(
    "configured,hard_deletes,expected",
    [
        (
            {},
            "ignore",
            "select `dbt_scd_id`, `id`, `name`, `dbt_updated_at`, "
            "`dbt_valid_from`, `dbt_valid_to` from "
            "(select *, snapshot_metadata from source) as _dbt_snapshot",
        ),
        (
            {},
            "new_record",
            "select `dbt_scd_id`, `id`, `name`, `dbt_updated_at`, "
            "`dbt_valid_from`, `dbt_valid_to`, `dbt_is_deleted` from "
            "(select *, snapshot_metadata from source) as _dbt_snapshot",
        ),
        (
            {"dbt_scd_id": "custom_scd"},
            "ignore",
            "select `custom_scd`, `id`, `name`, `dbt_updated_at`, "
            "`dbt_valid_from`, `dbt_valid_to` from "
            "(select *, snapshot_metadata from source) as _dbt_snapshot",
        ),
    ],
)
def test_initial_snapshot_projects_all_columns_with_scd_id_first(configured, hard_deletes, expected):
    env = _environment(configured, column_names=["id", "name"])
    sql = env.render_str(
        "{% from 'starrocks_snapshot.sql' import starrocks__snapshot_order_scd_id_first %}"
        "{{ starrocks__snapshot_order_scd_id_first(build_sql, source_sql, strategy) }}",
        build_sql="select *, snapshot_metadata from source",
        source_sql="select id, name from source",
        strategy={"hard_deletes": hard_deletes},
    )
    assert _normalize(sql) == expected


def test_partial_snapshot_columns_render_complete_insert_sql():
    env = _environment({"dbt_scd_id": "custom_scd"})
    sql = _render(env, "starrocks__snapshot_merge_sql_insert")
    assert _normalize(sql) == (
        "insert into `db`.`target` (`id`, `name`) "
        "select DBT_INTERNAL_SOURCE.`id`,DBT_INTERNAL_SOURCE.`name` "
        "from `db`.`tmp` as DBT_INTERNAL_SOURCE "
        "where DBT_INTERNAL_SOURCE.dbt_change_type = 'insert'"
    )
    assert "DBT_INTERNAL_SOURCE. " not in sql
