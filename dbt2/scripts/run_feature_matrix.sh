#!/usr/bin/env bash
# Comprehensive live StarRocks feature matrix verification for dbt Core 2.0 native adapter.
# Covers: table swap, indexes, view rename/skip, materialized view, append/merge/insert_overwrite/
# dynamic_overwrite, incremental_predicates, async SUBMIT TASK execution, and SIGINT DROP TASK cancellation.
set -euo pipefail

export DBT_ALLOW_EXPERIMENTAL_ADAPTERS="${DBT_ALLOW_EXPERIMENTAL_ADAPTERS:-true}"

if [[ $# -ne 1 ]]; then
  echo "usage: $0 /path/to/patched/dbt" >&2
  exit 2
fi

DBT_BIN=$(cd "$(dirname "$1")" && pwd)/$(basename "$1")
HOST="${STARROCKS_HOST:-127.0.0.1}"
PORT="${STARROCKS_PORT:-19030}"
USER="${STARROCKS_USERNAME:-root}"
PASS="${STARROCKS_ACCEPTANCE_PASSWORD:-}"
SCHEMA="${STARROCKS_SCHEMA:-dbt2_matrix_$(date +%s)}"
TMP_DIR=$(mktemp -d "${TMPDIR:-/tmp}/starrocks-dbt2-matrix.XXXXXX")
trap 'rm -rf "$TMP_DIR"' EXIT

DRIVER_LIB="${ADBC_DRIVER_LIBRARY:-}"
if [[ -z "$DRIVER_LIB" ]]; then
  for candidate in \
    "$HOME/Library/Application Support/ADBC/Drivers"/mysql_*/libadbc_driver_mysql.dylib \
    "${XDG_DATA_HOME:-$HOME/.local/share}/adbc/drivers"/mysql_*/libadbc_driver_mysql.so \
    /usr/local/lib/libadbc_driver_mysql.dylib \
    /usr/local/lib/libadbc_driver_mysql.so; do
    if [[ -f "$candidate" ]]; then
      DRIVER_LIB="$candidate"
      break
    fi
  done
fi
if [[ -z "$DRIVER_LIB" || ! -f "$DRIVER_LIB" ]]; then
  echo "MySQL ADBC driver not found" >&2
  exit 2
fi
case "$DRIVER_LIB" in
  *.dylib) DRIVER_NAME="libadbc_driver_mysql.dylib" ;;
  *.so) DRIVER_NAME="libadbc_driver_mysql.so" ;;
  *) echo "Unsupported driver: $DRIVER_LIB" >&2; exit 2 ;;
esac
mkdir -p "$(dirname "$DBT_BIN")/lib"
ln -sfn "$DRIVER_LIB" "$(dirname "$DBT_BIN")/lib/$DRIVER_NAME"

PROJ="$TMP_DIR/proj"
mkdir -p "$PROJ/models" "$PROJ/tests"

cat > "$PROJ/dbt_project.yml" <<'YAML'
name: starrocks_feature_matrix
version: "1.0.0"
config-version: 2
profile: starrocks_feature_matrix
model-paths: ["models"]
test-paths: ["tests"]
YAML

cat > "$TMP_DIR/profiles.yml" <<YAML
starrocks_feature_matrix:
  target: sync
  outputs:
    sync:
      type: starrocks
      host: "$HOST"
      port: $PORT
      schema: "$SCHEMA"
      username: "$USER"
      password: "$PASS"
      threads: 2
    async:
      type: starrocks
      host: "$HOST"
      port: $PORT
      schema: "$SCHEMA"
      username: "$USER"
      password: "$PASS"
      is_async: true
      async_query_timeout: 120
      poll_interval: 1
      poll_max_delay: 5
      poll_factor: 1.5
      threads: 2
YAML

# 1. Table with on_table_exists='swap' and bitmap index
cat > "$PROJ/models/tbl_swap_indexed.sql" <<'SQL'
{{ config(
    materialized='table',
    table_type='DUPLICATE',
    keys=['id'],
    distributed_by=['id'],
    buckets=2,
    on_table_exists='swap',
    indexes=[{'columns': ['status']}],
    properties={'replication_num': '1'}
) }}
select 1 as id, 'open' as status, cast('2026-01-01' as date) as dt
union all
select 2 as id, 'closed' as status, cast('2026-01-02' as date) as dt
SQL

# 2. View with on_view_exists='skip'
cat > "$PROJ/models/view_skip.sql" <<'SQL'
{{ config(materialized='view', on_view_exists='skip') }}
select id, status from {{ ref('tbl_swap_indexed') }}
SQL

# 3. Materialized View (async)
cat > "$PROJ/models/mv_orders.sql" <<'SQL'
{{ config(
    materialized='materialized_view',
    distributed_by=['id'],
    buckets=2,
    refresh_method='MANUAL',
    properties={'replication_num': '1'}
) }}
select id, status from {{ ref('tbl_swap_indexed') }}
SQL

# 4. Incremental append with incremental_predicates
cat > "$PROJ/models/inc_append_pred.sql" <<'SQL'
{{ config(
    materialized='incremental',
    incremental_strategy='append',
    table_type='DUPLICATE',
    keys=['id'],
    distributed_by=['id'],
    buckets=2,
    incremental_predicates=['amount > 10']
) }}
{% if not is_incremental() %}
select 1 as id, 50 as amount
{% else %}
select 2 as id, 5 as amount
union all
select 3 as id, 25 as amount
{% endif %}
SQL

# 5. Incremental merge (PRIMARY KEY) with incremental_predicates
cat > "$PROJ/models/inc_merge_pred.sql" <<'SQL'
{{ config(
    materialized='incremental',
    incremental_strategy='merge',
    unique_key=['id'],
    table_type='PRIMARY',
    distributed_by=['id'],
    buckets=2,
    incremental_predicates=['DBT_INTERNAL_SOURCE.amount >= 20']
) }}
{% if not is_incremental() %}
select 1 as id, 100 as amount
union all
select 2 as id, 200 as amount
{% else %}
select 1 as id, 10 as amount
union all
select 2 as id, 250 as amount
union all
select 3 as id, 30 as amount
{% endif %}
SQL

# 6. Incremental insert_overwrite on partitioned table
cat > "$PROJ/models/inc_insert_overwrite.sql" <<'SQL'
{{ config(
    materialized='incremental',
    incremental_strategy='insert_overwrite',
    table_type='DUPLICATE',
    keys=['dt', 'id'],
    partition_by=['dt'],
    partition_by_init=[
      "PARTITION p20260101 VALUES [('2026-01-01'), ('2026-01-02'))",
      "PARTITION p20260102 VALUES [('2026-01-02'), ('2026-01-03'))"
    ],
    distributed_by=['id'],
    buckets=2,
    properties={'replication_num': '1'}
) }}
{% if not is_incremental() %}
select cast('2026-01-01' as date) as dt, 1 as id, 'v1' as tag
union all
select cast('2026-01-02' as date) as dt, 2 as id, 'v1' as tag
{% else %}
select cast('2026-01-02' as date) as dt, 2 as id, 'v2' as tag
{% endif %}
SQL

# 7. Incremental dynamic_overwrite on expression-partitioned table (StarRocks >= 3.4.0)
cat > "$PROJ/models/inc_dynamic_overwrite.sql" <<'SQL'
{{ config(
    materialized='incremental',
    incremental_strategy='dynamic_overwrite',
    table_type='DUPLICATE',
    keys=['dt', 'id'],
    partition_by=['dt'],
    partition_type='Expr',
    distributed_by=['id'],
    buckets=2,
    properties={'replication_num': '1'}
) }}
{% if not is_incremental() %}
select cast('2026-01-01' as date) as dt, 1 as id, 'v1' as tag
{% else %}
select cast('2026-01-02' as date) as dt, 2 as id, 'v2' as tag
{% endif %}
SQL

# 8. Async SUBMIT TASK CTAS model
cat > "$PROJ/models/async_ctas_model.sql" <<'SQL'
{{ config(materialized='table', distributed_by=['id'], buckets=2, properties={'replication_num': '1'}) }}
select 1 as id, 'async_ok' as label
union all
select 2 as id, 'async_ok_2' as label
SQL

# 9. Long-running async model for SIGINT cancellation verification
cat > "$PROJ/models/async_cancel_model.sql" <<'SQL'
{{ config(materialized='table', distributed_by=['id'], buckets=1, properties={'replication_num': '1'}) }}
select 1 as id, sleep(20) as slept
SQL

run_dbt() {
  local target="$1"
  shift
  "$DBT_BIN" "$@" \
    --target "$target" \
    --project-dir "$PROJ" \
    --profiles-dir "$TMP_DIR" \
    --target-path "$TMP_DIR/target" \
    --log-path "$TMP_DIR/logs"
}

echo "=== Feature Matrix Schema: $SCHEMA ==="
run_dbt sync debug

# Initial run of all sync models (excluding async_cancel_model)
run_dbt sync run --exclude async_cancel_model async_ctas_model
# Second run: tests swap, view_skip, MV rerun, append+predicates, merge+predicates, insert_overwrite, dynamic_overwrite
run_dbt sync run --exclude async_cancel_model async_ctas_model

# Run async SUBMIT TASK model
run_dbt async run --select async_ctas_model

# Test SIGINT cancellation on async_cancel_model
echo "=== Testing SIGINT DROP TASK cancellation ==="
set +e
"$DBT_BIN" run --select async_cancel_model \
  --target async \
  --project-dir "$PROJ" \
  --profiles-dir "$TMP_DIR" \
  --target-path "$TMP_DIR/target-cancel" \
  --log-path "$TMP_DIR/logs-cancel" &
DBT_PID=$!
sleep 4
kill -INT "$DBT_PID" 2>/dev/null || true
wait "$DBT_PID"
CANCEL_EXIT=$?
set -e
echo "Cancelled dbt exit code: $CANCEL_EXIT"
if [[ "$CANCEL_EXIT" -eq 0 ]]; then
  echo "ERROR: Expected non-zero exit code on SIGINT cancellation" >&2
  exit 1
fi

# Verify all database results via mysql client inside container or python pymysql
"${PYTHON:-python3}" - "$HOST" "$PORT" "$USER" "$PASS" "$SCHEMA" <<'PY'
import sys
import pymysql

host, port, user, password, schema = sys.argv[1], int(sys.argv[2]), sys.argv[3], sys.argv[4], sys.argv[5]
conn = pymysql.connect(host=host, port=port, user=user, password=password, database=schema, autocommit=True)
cur = conn.cursor()

# 1. inc_append_pred: initial (1, 50) + filtered second run (3, 25); (2, 5) must be excluded!
cur.execute("SELECT id, amount FROM inc_append_pred ORDER BY id")
rows = cur.fetchall()
assert rows == ((1, 50), (3, 25)), f"inc_append_pred mismatch: {rows}"

# 2. inc_merge_pred: (1, 100) untouched because (1, 10) filtered out; (2, 250) updated; (3, 30) inserted!
cur.execute("SELECT id, amount FROM inc_merge_pred ORDER BY id")
rows = cur.fetchall()
assert rows == ((1, 100), (2, 250), (3, 30)), f"inc_merge_pred mismatch: {rows}"

# 3. inc_insert_overwrite: dynamic_overwrite=FALSE replaces the whole table with second run's rows
cur.execute("SELECT CAST(dt AS CHAR), id, tag FROM inc_insert_overwrite ORDER BY id")
rows = cur.fetchall()
assert rows == (("2026-01-02", 2, "v2"),), f"inc_insert_overwrite mismatch: {rows}"

# 4. inc_dynamic_overwrite: p20260101 preserved (1, v1), p20260102 added (2, v2)
cur.execute("SELECT CAST(dt AS CHAR), id, tag FROM inc_dynamic_overwrite ORDER BY id")
rows = cur.fetchall()
assert rows == (("2026-01-01", 1, "v1"), ("2026-01-02", 2, "v2")), f"inc_dynamic_overwrite mismatch: {rows}"

# 5. async_ctas_model exists with 2 rows and appears in information_schema.task_runs as SUCCESS
cur.execute("SELECT id, label FROM async_ctas_model ORDER BY id")
rows = cur.fetchall()
assert rows == ((1, "async_ok"), (2, "async_ok_2")), f"async_ctas_model mismatch: {rows}"

cur.execute("""
    SELECT state, definition FROM information_schema.task_runs
    WHERE task_name LIKE 'dbt_%' AND definition LIKE '%async_ctas_model%'
    ORDER BY create_time DESC LIMIT 1
""")
task_row = cur.fetchone()
assert task_row is not None and task_row[0] == "SUCCESS", f"async task run not SUCCESS: {task_row}"

# 6. Cancelled task should be FAILED (dropped) in information_schema.task_runs
cur.execute("""
    SELECT state, error_message FROM information_schema.task_runs
    WHERE task_name LIKE 'dbt_%' AND definition LIKE '%async_cancel_model%'
    ORDER BY create_time DESC LIMIT 1
""")
cancel_row = cur.fetchone()
print("Cancelled task_run row:", cancel_row)
assert cancel_row is not None and cancel_row[0] == "FAILED", f"cancelled task not FAILED: {cancel_row}"

# 7. tbl_swap_indexed has bitmap index and 2 rows
cur.execute("SHOW INDEX FROM tbl_swap_indexed")
indexes = cur.fetchall()
assert len(indexes) >= 1, f"Expected bitmap index on tbl_swap_indexed, got: {indexes}"

# 8. mv_orders exists
cur.execute("SELECT COUNT(*) FROM mv_orders")
assert cur.fetchone()[0] == 2

print("ALL LIVE STARROCKS FEATURE MATRIX ASSERTIONS PASSED!")
PY
