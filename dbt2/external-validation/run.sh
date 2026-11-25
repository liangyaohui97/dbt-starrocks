#!/usr/bin/env bash
set -euo pipefail

if [[ $# -ne 1 ]]; then
  echo "usage: bash $0 /path/to/patched/dbt" >&2
  exit 2
fi

DBT_BIN=$(cd "$(dirname "$1")" && pwd)/$(basename "$1")
PROJECT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
TMP_DIR=$(mktemp -d "${TMPDIR:-/tmp}/starrocks-dbt2-iceberg.XXXXXX")
trap 'rm -rf "$TMP_DIR"' EXIT

# Install the MySQL ADBC library beside the binary or on its library search path first.
export DBT_ALLOW_EXPERIMENTAL_ADAPTERS=true
export STARROCKS_HOST="${STARROCKS_HOST:-localhost}"
export STARROCKS_PORT="${STARROCKS_PORT:-9030}"
export STARROCKS_USERNAME="${STARROCKS_USERNAME:-root}"
export STARROCKS_CATALOG="${STARROCKS_CATALOG:-iceberg_catalog}"
export STARROCKS_SCHEMA="${STARROCKS_SCHEMA:-dbt2_iceberg_$(date +%s)}"
export DBT_SEND_ANONYMOUS_USAGE_STATS=false
cat > "$TMP_DIR/profiles.yml" <<'YAML'
starrocks_dbt2_iceberg:
  target: acceptance
  outputs:
    acceptance:
      type: starrocks
      host: "{{ env_var('STARROCKS_HOST') }}"
      port: "{{ env_var('STARROCKS_PORT') | int }}"
      username: "{{ env_var('STARROCKS_USERNAME') }}"
      password: "{{ env_var('STARROCKS_ACCEPTANCE_PASSWORD', '') }}"
      catalog: "{{ env_var('STARROCKS_CATALOG') }}"
      schema: "{{ env_var('STARROCKS_SCHEMA') }}"
      threads: 2
YAML

run_dbt() {
  "$DBT_BIN" "$@" --project-dir "$PROJECT_DIR" --profiles-dir "$TMP_DIR" \
    --target-path "$TMP_DIR/target" --log-path "$TMP_DIR/logs"
}

printf 'Iceberg target %s / %s\n' "$STARROCKS_CATALOG" "$STARROCKS_SCHEMA"
models=(iceberg_table iceberg_append)
rerun=(iceberg_append)
tests=(iceberg_object_contents)
if [[ "${STARROCKS_ICEBERG_VIEWS:-0}" == "1" ]]; then
  models+=(iceberg_view)
  rerun+=(iceberg_view)
  tests+=(iceberg_view_contents)
fi

run_dbt debug
run_dbt run --full-refresh --select "${models[@]}"
run_dbt run --select "${rerun[@]}"
run_dbt test --select "${tests[@]}"
run_dbt compile --write-catalog --select "${models[@]}"
python3 - "$TMP_DIR/target/catalog.json" "${models[@]}" <<'PY'
import json
import os
import sys
from pathlib import Path

catalog = json.loads(Path(sys.argv[1]).read_text())
for name in sys.argv[2:]:
    node = catalog["nodes"][f"model.starrocks_dbt2_iceberg.{name}"]
    assert node["metadata"]["schema"] == os.environ["STARROCKS_SCHEMA"], node
    assert node["metadata"]["database"] == os.environ["STARROCKS_CATALOG"], node
    assert "id" in node["columns"], node
print("Catalog entries describe the selected Iceberg relations and their id columns.")
PY
