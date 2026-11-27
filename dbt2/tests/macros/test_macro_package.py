"""Static conformance checks for the dbt Core v2 StarRocks macro package.

These tests deliberately do not import dbt: Core v2 is a standalone Rust binary.
They guard the Jinja/MiniJinja boundary and the native contracts the Rust adapter
must provide.
"""

from collections import Counter
from pathlib import Path
import re

import pytest


DBT2_ROOT = Path(__file__).resolve().parents[2]
PACKAGE_ROOT = DBT2_ROOT / "macros" / "dbt-starrocks"
SQL_FILES = sorted((PACKAGE_ROOT / "macros").rglob("*.sql"))


REQUIRED_DISPATCH_MACROS = {
    "starrocks__check_schema_exists",
    "starrocks__concat",
    "starrocks__create_csv_table",
    "starrocks__create_table_as",
    "starrocks__create_view_as",
    "starrocks__current_timestamp",
    "starrocks__dateadd",
    "starrocks__datediff",
    "starrocks__drop_relation",
    "starrocks__drop_schema",
    "starrocks__generate_database_name",
    "starrocks__get_catalog",
    "starrocks__get_catalog_for_single_relation",
    "starrocks__get_catalog_relations",
    "starrocks__get_columns_in_relation",
    "starrocks__get_batch_size",
    "starrocks__get_create_materialized_view_as_sql",
    "starrocks__get_incremental_append_sql",
    "starrocks__get_incremental_default_sql",
    "starrocks__get_incremental_dynamic_overwrite_sql",
    "starrocks__get_incremental_insert_overwrite_sql",
    "starrocks__get_incremental_microbatch_sql",
    "starrocks__get_materialized_view_configuration_changes",
    "starrocks__get_replace_materialized_view_sql",
    "starrocks__list_relations_without_caching",
    "starrocks__list_schemas",
    "starrocks__load_csv_rows",
    "starrocks__refresh_materialized_view",
    "starrocks__rename_relation",
    "starrocks__snapshot_hash_arguments",
    "starrocks__snapshot_merge_sql",
    "starrocks__snapshot_string_as_time",
    "starrocks__type_bigint",
    "starrocks__type_boolean",
    "starrocks__type_float",
    "starrocks__type_int",
    "starrocks__type_numeric",
    "starrocks__type_string",
    "starrocks__type_timestamp",
}

REQUIRED_MATERIALIZATIONS = {
    "table",
    "view",
    "incremental",
    "snapshot",
    "materialized_view",
}

FORBIDDEN_PATTERNS = {
    "Python server-version method": r"adapter\.current_version\s*\(",
    "Python relation type map": r"relation\.(?:init_type_map|get_type_by_desc)\s*\(",
    "Python adapter column creation": r"adapter\.create_columns\s*\(",
    "Python DBAPI handle": r"(?:connection|conn)\.handle\b",
    "MySQL connector import": r"(?:import|from)\s+mysql\.connector",
    "v1 adapter import": r"(?:import|from)\s+dbt\.adapters",
    "v1 compiled_sql field": r"model\s*\[\s*['\"]compiled_sql['\"]\s*\]",
    "v1 Relation factory": r"adapter\.Relation\.create\s*\(",
    "v2-unsupported config validator": r"config\.get\s*\([^)]*validator\s*=",
    "Python variadic macro": r"\{%-?\s*macro\s+\w+\([^)]*(?:\*args|\*\*kwargs)",
    "async task submission in Jinja": r"\bsubmit\s+(?:/\*.*?\*/\s*)?task\b",
}

BLOCK_PAIRS = {
    "macro": "endmacro",
    "materialization": "endmaterialization",
    "call": "endcall",
    "if": "endif",
    "for": "endfor",
}


def _contents():
    assert SQL_FILES, f"No SQL macro files found under {PACKAGE_ROOT}"
    return {path: path.read_text(encoding="utf-8") for path in SQL_FILES}


def _macro_definitions(contents):
    definitions = {}
    for path, text in contents.items():
        for match in re.finditer(r"\{%-?\s*macro\s+(\w+)\s*\(", text):
            definitions.setdefault(match.group(1), []).append((path, match.start()))
    return definitions


def test_embedded_package_layout_and_name():
    project = (PACKAGE_ROOT / "dbt_project.yml").read_text(encoding="utf-8")
    assert re.search(r"(?m)^name:\s*dbt_starrocks\s*$", project)
    assert re.search(r"(?m)^config-version:\s*2\s*$", project)
    assert re.search(r'(?m)^macro-paths:\s*\["macros"\]\s*$', project)

    allowed_metadata = {"dbt_project.yml"}
    for path in PACKAGE_ROOT.rglob("*"):
        if not path.is_file():
            continue
        relative = path.relative_to(PACKAGE_ROOT)
        if relative.parts[0] == "macros":
            assert path.suffix == ".sql", f"Unexpected non-SQL macro asset: {relative}"
        else:
            assert str(relative) in allowed_metadata, f"Not embeddable by Core v2: {relative}"


def test_required_dispatch_macros_exist_once_and_are_annotated():
    contents = _contents()
    definitions = _macro_definitions(contents)
    missing = REQUIRED_DISPATCH_MACROS - definitions.keys()
    assert not missing, f"Missing required v2 dispatch macros: {sorted(missing)}"

    duplicates = {name: paths for name, paths in definitions.items() if len(paths) != 1}
    assert not duplicates, f"Macro names must be unique in the package: {duplicates}"

    for name in REQUIRED_DISPATCH_MACROS:
        path, offset = definitions[name][0]
        prefix = contents[path][max(0, offset - 400):offset]
        assert "-- funcsign:" in prefix, f"{name} lacks a v2 funcsign annotation ({path})"


def test_exactly_one_materialization_per_supported_resource():
    contents = _contents()
    found = Counter()
    for path, text in contents.items():
        for match in re.finditer(
            r"\{%-?\s*materialization\s+(\w+)\s*,\s*adapter\s*=\s*['\"]starrocks['\"]",
            text,
        ):
            found[match.group(1)] += 1
    assert dict(found) == {name: 1 for name in REQUIRED_MATERIALIZATIONS}


@pytest.mark.parametrize("label,pattern", sorted(FORBIDDEN_PATTERNS.items()))
def test_python_only_or_v1_contracts_are_absent(label, pattern):
    offenders = []
    for path, text in _contents().items():
        for match in re.finditer(pattern, text, flags=re.IGNORECASE | re.DOTALL):
            line = text.count("\n", 0, match.start()) + 1
            offenders.append(f"{path.relative_to(DBT2_ROOT)}:{line}: {match.group(0)}")
    assert not offenders, f"{label}:\n" + "\n".join(offenders)


def test_jinja_blocks_are_balanced():
    for path, text in _contents().items():
        # Comments can contain example tags; remove them before scanning.
        scanned = re.sub(r"{#.*?#}", "", text, flags=re.DOTALL)
        stack = []
        for match in re.finditer(r"\{%(-?)\s*(\w+)(.*?)-?%\}", scanned, flags=re.DOTALL):
            tag = match.group(2)
            line = scanned.count("\n", 0, match.start()) + 1
            if tag in BLOCK_PAIRS:
                stack.append((tag, line))
            elif tag in BLOCK_PAIRS.values():
                expected = BLOCK_PAIRS[stack[-1][0]] if stack else None
                assert expected == tag, (
                    f"{path.relative_to(DBT2_ROOT)}:{line}: unexpected {tag}; "
                    f"expected {expected}, stack={stack}"
                )
                stack.pop()
        assert not stack, f"{path.relative_to(DBT2_ROOT)}: unclosed Jinja blocks: {stack}"


def test_external_catalog_relations_are_fully_qualified():
    contents = _contents()
    table_sql = contents[PACKAGE_ROOT / "macros/materializations/models/table.sql"]
    relation_sql = contents[PACKAGE_ROOT / "macros/adapters/relation.sql"]
    assert "create table {{ relation }}" in table_sql
    assert "relation.include(database=False)" not in table_sql
    assert "swap with `{{ second_relation.identifier }}`" in relation_sql


def test_complex_column_introspection_has_no_python_relation_dependency():
    contents = _contents()
    columns_sql = contents[PACKAGE_ROOT / "macros/adapters/columns.sql"]
    assert "desc {{ relation }}" in columns_sql
    assert "namespace(dtype=row[1])" in columns_sql
    assert "api.Column(row[0], ns.dtype" in columns_sql




def test_list_schemas_uses_native_name_column():
    contents = _contents()
    metadata_sql = contents[PACKAGE_ROOT / "macros/adapters/metadata.sql"]
    assert "select distinct schema_name as name" in metadata_sql


def test_snapshot_create_schema_uses_v2_relation_signature():
    contents = _contents()
    snapshot_sql = contents[PACKAGE_ROOT / "macros/materializations/snapshot/snapshot.sql"]
    assert "create_schema(model.database, model.schema)" not in snapshot_sql
    assert "schema_relation = api.Relation.create(" in snapshot_sql
    assert "create_schema(schema_relation)" in snapshot_sql




def test_funcsigns_reject_bare_struct_types():
    offenders = []
    pattern = re.compile(r"funcsign:[^\n]*\bstruct\s*(?:,|\))")
    for path, text in _contents().items():
        for match in pattern.finditer(text):
            line = text.count("\n", 0, match.start()) + 1
            offenders.append(f"{path.relative_to(DBT2_ROOT)}:{line}: {match.group(0)}")
    assert not offenders, "Bare struct types are invalid in dbt Core v2 funcsigns:\n" + "\n".join(offenders)


def test_incremental_strategies_apply_and_validate_predicates():
    contents = _contents()
    strategy_sql = contents[
        PACKAGE_ROOT / "macros/materializations/models/incremental_strategy.sql"
    ]
    assert "arg_dict.get('incremental_predicates')" in strategy_sql
    assert "dbt_internal_dest" in strategy_sql
    for strategy in (
        "append",
        "merge",
        "default",
        "insert_overwrite",
        "dynamic_overwrite",
    ):
        expected = "starrocks__normalize_incremental_predicates('" + strategy + "', arg_dict)"
        assert expected in strategy_sql, f"{strategy} must normalize and validate predicates"



def test_snapshot_column_defaults_merge_partial_config():
    contents = _contents()
    snapshot_sql = contents[PACKAGE_ROOT / "macros/materializations/snapshot/snapshot.sql"]
    assert "configured.get('dbt_scd_id') or defaults.dbt_scd_id" in snapshot_sql
    assert "configured.get('dbt_change_type') or 'dbt_change_type'" in snapshot_sql
    assert "configured.get('dbt_valid_to') or defaults.dbt_valid_to" in snapshot_sql
    assert snapshot_sql.count("starrocks__snapshot_columns()") >= 3
    assert "config.get('snapshot_table_column_names') or get_snapshot_table_column_names()" not in snapshot_sql



def test_snapshot_tables_enforce_primary_key_scd_config():
    contents = _contents()
    helpers_sql = contents[PACKAGE_ROOT / "macros/adapters/relation_helpers.sql"]
    assert "materialized == 'snapshot'" in helpers_sql
    assert "set table_type = 'PRIMARY'" in helpers_sql
    assert "set keys = [snapshot_scd_id]" in helpers_sql
    assert "Snapshot tables require table_type=PRIMARY" in helpers_sql
    assert "Snapshot tables require keys=[dbt_scd_id]" in helpers_sql
    assert "explicit_table_type | upper != 'PRIMARY'" in helpers_sql
    assert "configured_keys != [snapshot_scd_id]" in helpers_sql


def test_snapshot_upsert_has_no_update_join_or_derived_source():
    contents = _contents()
    snapshot_sql = contents[PACKAGE_ROOT / "macros/materializations/snapshot/snapshot.sql"]
    match = re.search(
        r"\{%-?\s*macro\s+starrocks__snapshot_merge_sql_update\b.*?\{%-?\s*endmacro\s*-?%\}",
        snapshot_sql,
        flags=re.DOTALL,
    )
    assert match is not None
    body = re.sub(r"{#.*?#}", "", match.group(0), flags=re.DOTALL)
    sql_body = re.sub(r"{{.*?}}", "", body, flags=re.DOTALL)
    sql_body = re.sub(r"{%.*?%}", "", sql_body, flags=re.DOTALL)
    assert "insert into {{ target }}" in body
    assert "in ('update', 'delete')" in body
    assert not re.search(r"(?m)^\s*update\b|\bjoin\b|\bfrom\s*\(", sql_body, flags=re.IGNORECASE)


def test_initial_snapshot_orders_scd_id_first():
    contents = _contents()
    snapshot_sql = contents[PACKAGE_ROOT / "macros/materializations/snapshot/snapshot.sql"]
    assert "get_columns_in_query(source_sql)" in snapshot_sql
    assert "get_quoted_csv(ordered.names)" in snapshot_sql
    assert "as _dbt_snapshot" in snapshot_sql
    assert "columns.dbt_updated_at, columns.dbt_valid_from, columns.dbt_valid_to" in snapshot_sql
    assert "strategy.hard_deletes != 'ignore'" in snapshot_sql
    assert "starrocks__snapshot_order_scd_id_first(build_sql, model['compiled_code'], strategy)" in snapshot_sql



def test_snapshot_staging_uses_plain_ctas_without_target_key_config():
    contents = _contents()
    snapshot_sql = contents[PACKAGE_ROOT / "macros/materializations/snapshot/snapshot.sql"]
    assert "build_snapshot_staging_table(" not in snapshot_sql
    assert "make_temp_relation(target_relation).incorporate(type='table')" in snapshot_sql
    assert "create table {{ staging_table }} as {{ staging_sql }}" in snapshot_sql


def test_seed_loader_uses_literals_not_bind_parameters():
    contents = _contents()
    seeds_sql = contents[PACKAGE_ROOT / "macros/materializations/seeds.sql"]
    assert "{% macro starrocks__load_csv_rows" in seeds_sql
    assert "batch(get_batch_size())" in seeds_sql
    assert "adapter.add_query(sql, abridge_sql_log=true)" in seeds_sql
    assert "bindings=" not in seeds_sql
    assert "get_binding_char" not in seeds_sql
    assert "NO_BACKSLASH_ESCAPES" in seeds_sql
    assert "value is none" in seeds_sql
    assert "value is boolean" in seeds_sql
    assert "value is number" in seeds_sql


def test_seed_type_overrides_are_preserved():
    contents = _contents()
    seeds_sql = contents[PACKAGE_ROOT / "macros/materializations/seeds.sql"]
    assert "column_override.get(col_name, inferred_type)" in seeds_sql
    assert "adapter.convert_type(agate_table, loop.index0)" in seeds_sql


def test_no_unfilled_runtime_placeholders():
    pattern = re.compile(r"\{\{(?:SECRET_[a-z0-9]+|PASSWORD_[a-z0-9]+)\}\}")
    offenders = []
    for path, text in _contents().items():
        for match in pattern.finditer(text):
            line = text.count("\n", 0, match.start()) + 1
            offenders.append(f"{path.relative_to(DBT2_ROOT)}:{line}: {match.group(0)}")
    assert not offenders, "Unfilled runtime placeholders:\n" + "\n".join(offenders)
