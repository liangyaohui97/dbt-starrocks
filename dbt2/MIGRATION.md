# Upgrading from dbt Core 1.x (`dbt-starrocks` Python) to dbt Core 2.0 Native StarRocks Adapter

dbt Core 2.0 is a standalone Rust/ADBC binary and does not load Python `AdapterPlugin` packages. Upgrading an existing dbt 1.x StarRocks project requires replacing the Python `dbt-core` + `dbt-starrocks` environment with the patched dbt Core 2.0 binary, installing the MySQL ADBC driver, and updating a few profile and model configurations.

## 1. Replace the runtime environment

1. Uninstall or stop using the Python v1 environment (`dbt-core`, `dbt-starrocks`).
2. Build the patched dbt Core `v2.0.11` binary:

```bash
git clone --depth 1 --branch v2.0.11 https://github.com/dbt-labs/dbt.git ../dbt-core-v2
python3 dbt2/scripts/apply_dbt2_patch.py ../dbt-core-v2 --check
python3 dbt2/scripts/apply_dbt2_patch.py ../dbt-core-v2
cd ../dbt-core-v2
cargo build --release -p dbt-sa-cli
```

3. Install the community MySQL ADBC driver (`0.8.0`) and place it beside the `dbt` binary so dbt can load it at runtime:

```bash
uv tool run dbc install mysql=0.8.0
mkdir -p ../dbt-core-v2/target/release/lib
# macOS (arm64 / x86_64):
ln -sfn "$HOME/Library/Application Support/ADBC/Drivers"/mysql_*/libadbc_driver_mysql.dylib \
  ../dbt-core-v2/target/release/lib/libadbc_driver_mysql.dylib
# Linux:
# ln -sfn "${XDG_DATA_HOME:-$HOME/.local/share}/adbc/drivers"/mysql_*/libadbc_driver_mysql.so \
#   ../dbt-core-v2/target/release/lib/libadbc_driver_mysql.so
```

4. Enable experimental native adapters in your shell or CI environment:

```bash
export DBT_ALLOW_EXPERIMENTAL_ADAPTERS=true
```

## 2. Update `profiles.yml`

Most v1 fields work without change (`type: starrocks`, `host`, `port`, `username`/`user`, `password`/`pass`, `catalog`, `schema`, `threads`, `is_async`, `async_query_timeout`, `poll_interval`, `poll_max_delay`, `poll_factor`). Check these breaking changes:

| v1 setting | v2 behavior / migration |
|---|---|
| `ssl_ca: /path/to/ca.pem` | Rejected explicitly. Remove `ssl_ca` from `profiles.yml`, set `ssl_verify_cert: true`, and export `SSL_CERT_FILE=/path/to/ca.pem` before running `dbt`. |
| `ssl_cert`, `ssl_key`, `ssl_verify_identity: false` | Rejected explicitly by the MySQL ADBC driver path. Remove them and use `ssl_verify_cert: true` with system trust or `SSL_CERT_FILE`. |
| `auth_plugin` (other than `mysql_native_password`), `openid_token_file` | Rejected explicitly. Only username/password auth (`mysql_native_password`) is supported by the MySQL ADBC driver. |
| `database` | Optional legacy alias only; if set, it must equal `schema`. Use `catalog` for external catalogs (default `default_catalog`). |
| `use_pure`, `version` | Not needed. The native adapter detects StarRocks version via `select current_version()`. |
| `connect_timeout`, `read_timeout`, `write_timeout` | Bare integers (e.g. `10`) are treated as seconds (`10s`); Go-style units (`500ms`, `1s`, `1m`) are preserved as-is. |

You can also generate a fresh profile interactively with `dbt init` (StarRocks is included in the interactive and headless profile setup).

## 3. Update `dbt_project.yml` and model configs

1. **Bitmap indexes (`indexes` / `indexs`)**:
   - In dbt Core 2.0, `indexes` uses typed list columns:
     ```sql
     {{ config(materialized='table', indexes=[{'columns': ['status']}]) }}
     ```
   - Replace v1 string-typed `columns: 'status'` with a list `columns: ['status']`.
2. **Incremental strategies and `incremental_predicates`**:
   - Supported strategies: `append` (DUPLICATE KEY), `merge` (PRIMARY KEY upsert), `insert_overwrite`, `dynamic_overwrite` (StarRocks >= 3.4.0; requires expression partitioning such as `partition_type='Expr'` to preserve untouched partitions), `microbatch`, and `default`.
   - `incremental_predicates` / `predicates` filter rows read from the staging relation (`DBT_INTERNAL_SOURCE` or bare column names). Predicates referencing `DBT_INTERNAL_DEST` fail with a compiler error because StarRocks has no SQL `MERGE` statement.
3. **Snapshots**:
   - Native v2 snapshots require `table_type='PRIMARY'` with `keys=['dbt_scd_id']` (applied automatically unless overridden with an incompatible key type). Repeated runs use `INSERT INTO` upserts instead of `UPDATE ... JOIN`.
4. **Seeds**:
   - StarRocks 4.1.8 rejects prepared statements via MySQL ADBC (Error 1295), so v2 seeds load data using batched escaped literal `INSERT` statements. Ensure `NO_BACKSLASH_ESCAPES` is not enabled in `sql_mode`.
5. **External catalogs (Iceberg)**:
   - Configure `catalog: <external_catalog>` in the profile or model config. Dotted namespaces (e.g. `dbt2_external.nested`) are quoted as a single identifier and created on first connection when the user has `CREATE DATABASE` permission.
   - Because StarRocks returns `NULL` for Iceberg `UPDATE_TIME`, configure `loaded_at_field` or `loaded_at_query` on Iceberg sources if you use `dbt source freshness`.
6. **Async execution (`SUBMIT TASK`)**:
   - Set `is_async: true` in `profiles.yml` (with optional `async_query_timeout`, `poll_interval`, `poll_max_delay`, `poll_factor`). Eligible `CREATE TABLE ... SELECT`, `INSERT INTO`, `INSERT OVERWRITE`, and `CACHE SELECT` statements run via `SUBMIT TASK` and issue `DROP TASK` on a separate connection on `Ctrl-C` or timeout.

## 4. Validate the migrated project

Run the following sequence against a non-production StarRocks schema first:

```bash
export DBT_ALLOW_EXPERIMENTAL_ADAPTERS=true
dbt debug
dbt parse
dbt seed --full-refresh
dbt run
dbt test
dbt snapshot
dbt source freshness
dbt docs generate
```
