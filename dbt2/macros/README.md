# dbt Core v2 StarRocks macro package

This directory contains the Jinja/MiniJinja slice of a native dbt Core v2
StarRocks adapter. Core v2 is a Rust/ADBC application and does not load
Python adapter plugins, so these files are **not sufficient on their own**. The
Rust adapter, profile schema, driver, auth, type operations and capability layer
must be integrated into dbt Core first.

## Embedded package layout

Copy `dbt-starrocks/` to:

```text
crates/dbt-loader/src/dbt_macro_assets/dbt-starrocks/
```

The package project name is `dbt_starrocks` and the profile adapter type is
`starrocks`. Core v2's internal package loader only embeds `dbt_project.yml`
and files below `macros/` (or `tests/`); do not add Python modules or arbitrary
resources inside the embedded package.

## Ported surface

- table, view, incremental, snapshot and asynchronous materialized-view
  materializations
- seed table creation and batched literal row loading (Core v2's default seed
  materialization supplies truncate/reset behavior)
- columns, relations, schemas, catalog and catalog-by-relation metadata
- incremental strategy SQL and validation
- freshness, date arithmetic, concat and data-type dispatch macros
- internal/external catalog helpers and nested namespace-safe relation rendering

## Deliberate v2 changes

- Complex `ARRAY`/`STRUCT`/`MAP` column types are reconstructed from `DESC`
  rows in Jinja. The v1 Python `Relation.init_type_map` and
  `Relation.get_type_by_desc` methods do not exist in Core v2.
- Version-gate errors no longer call `adapter.current_version()`. The native
  adapter must implement `adapter.is_before_version()` for StarRocks;
  Core v2's current implementation of that method is ClickHouse-specific.
- External-catalog CTAS renders the full relation instead of dropping its
  database/catalog component. Table exchange renders both full relations.
- Incremental initializes optional state explicitly and guards absent relations,
  matching MiniJinja's stricter undefined behavior. Strategies that cannot
  honor `incremental_predicates`/`predicates` reject them explicitly instead of
  silently loading unfiltered rows.
- Snapshots use a `PRIMARY KEY(dbt_scd_id)` table. Initial SQL puts the SCD id
  first, and repeated runs upsert update/delete records with literal `INSERT`
  because StarRocks does not support the required `UPDATE`/`JOIN` form.
- The duplicate legacy table materialization file is retained as an empty
  compatibility marker so it cannot register a second materialization.


## Non-bind seed loading

MySQL ADBC 0.8.0 can execute literal CRUD against StarRocks 4.1.8, but
prepared/bound parameters fail with server Error 1295. The package therefore
overrides `load_csv_rows` and emits batched literal `INSERT ... VALUES`
statements through `adapter.add_query` without a `bindings` argument.

- Default batch size is 1,000 rows.
- `NULL`, booleans and numbers are emitted unquoted.
- Strings, dates, datetimes and decimal objects are emitted as escaped string
  literals; configured `column_types` still take precedence over inferred types.
- Backslashes and MySQL control characters are escaped. The loader refuses
  sessions with `NO_BACKSLASH_ESCAPES` rather than silently changing data.
- Each batch is one statement; the loader does not rely on multi-statements or
  `executemany`.

Golden rendering tests live in
[dbt2/tests/macros/test_seed_literals.py](../tests/macros/test_seed_literals.py)
and require the optional `minijinja` test dependency.

## Required Rust contracts

The Rust integration must provide:

- `AdapterType::StarRocks`, a `DbConfig` profile variant, auth/backend
  selection and the `dbt-starrocks` internal macro package.
- StarRocks server capability detection for `is_before_version`.
- StarRocks type operations, including decimal seeds mapping to `double`
  rather than `float8`.
- Relation quoting/rendering, metadata result parsing and the standard v2 adapter
  methods used by the macros (columns, schema checks, catalog, constraints,
  incremental strategy dispatch, snapshot target validation and hard deletes).
- Typed config fields used by the package: `keys`, `partition_by_init`,
  `distributed_by`, `properties`, `microbatch_use_dynamic_overwrite`,
  `indexs`, `partition_type`, `refresh_method`, `on_table_exists` and
  `on_view_exists`.

Async `SUBMIT TASK` execution, polling, task cancellation, MySQL-connector
credentials, TLS/OIDC option translation and DBAPI type-code conversion are
Python/runtime behaviors. They are intentionally absent from this macro package
and must be implemented in Rust (or documented as unsupported in the first v2
release).

## Validation

```bash
python3 -m pytest -q dbt2/tests/macros/test_macro_package.py
```

The static suite inventories required dispatch macros, rejects duplicate
materializations and Python-only/v1 adapter calls, checks Jinja block balance and
verifies external-catalog rendering. It does not replace end-to-end tests against
a built dbt Core v2 binary and StarRocks.
