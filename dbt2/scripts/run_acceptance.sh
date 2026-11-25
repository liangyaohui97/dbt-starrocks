#!/usr/bin/env bash
# Black-box acceptance run for a dbt binary built with the StarRocks v2 patch.
set -euo pipefail

# The native StarRocks adapter is experimental until upstream acceptance.
export DBT_ALLOW_EXPERIMENTAL_ADAPTERS="${DBT_ALLOW_EXPERIMENTAL_ADAPTERS:-true}"

if [[ $# -ne 1 ]]; then
  echo "usage: $0 /path/to/patched/dbt" >&2
  exit 2
fi

DBT_BIN=$(cd "$(dirname "$1")" && pwd)/$(basename "$1")
PROJECT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")/../acceptance" && pwd)
TMP_DIR=$(mktemp -d "${TMPDIR:-/tmp}/starrocks-dbt2-acceptance.XXXXXX")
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
  echo "MySQL ADBC driver not found; set ADBC_DRIVER_LIBRARY to libadbc_driver_mysql.dylib/.so" >&2
  exit 2
fi
case "$DRIVER_LIB" in
  *.dylib) DRIVER_NAME="libadbc_driver_mysql.dylib" ;;
  *.so) DRIVER_NAME="libadbc_driver_mysql.so" ;;
  *.dll) DRIVER_NAME="adbc_driver_mysql.dll" ;;
  *) echo "Unsupported ADBC driver filename: $DRIVER_LIB" >&2; exit 2 ;;
esac
LIB_DIR="$(dirname "$DBT_BIN")/lib"
mkdir -p "$LIB_DIR"
DRIVER_LINK="$LIB_DIR/$DRIVER_NAME"
if [[ -e "$DRIVER_LINK" && "$(readlink "$DRIVER_LINK")" != "$DRIVER_LIB" ]]; then
  echo "Refusing to replace existing driver link: $DRIVER_LINK" >&2
  exit 2
fi
ln -sfn "$DRIVER_LIB" "$DRIVER_LINK"
export ADBC_DRIVER_LIBRARY="$DRIVER_LIB"

SCHEMA="${STARROCKS_SCHEMA:-dbt2_acceptance_$(date +%s)}"
if [[ "${STARROCKS_PRECREATE_SCHEMA:-0}" == "1" ]]; then
  "${PYTHON:-python3}" - "$SCHEMA" <<'PY'
import os
import sys
import pymysql
schema = sys.argv[1].replace("`", "``")
with pymysql.connect(
    host=os.environ.get("STARROCKS_HOST", "localhost"),
    port=int(os.environ.get("STARROCKS_PORT", "9030")),
    user=os.environ.get("STARROCKS_USERNAME", "root"),
    password=os.environ.get("STARROCKS_ACCEPTANCE_PASSWORD", ""),
    autocommit=True,
) as connection:
    with connection.cursor() as cursor:
        cursor.execute(f"CREATE DATABASE IF NOT EXISTS `{schema}`")
PY
fi
TLS_PROFILE=""
CONNECT_TIMEOUT_PROFILE=""
if [[ -n "${STARROCKS_CONNECT_TIMEOUT:-}" ]]; then
  CONNECT_TIMEOUT_PROFILE="      connect_timeout: $STARROCKS_CONNECT_TIMEOUT"
fi
if [[ -n "${STARROCKS_SSL_CA:-}" ]]; then
  export SSL_CERT_FILE="$STARROCKS_SSL_CA"
  TLS_PROFILE="      ssl_verify_cert: true"
fi
cat > "$TMP_DIR/profiles.yml" <<YAML
starrocks_dbt2_acceptance:
  target: acceptance
  outputs:
    acceptance:
      type: starrocks
      host: "${STARROCKS_HOST:-localhost}"
      port: ${STARROCKS_PORT:-9030}
      schema: "$SCHEMA"
      username: "${STARROCKS_USERNAME:-root}"
      password: "{{ env_var('STARROCKS_ACCEPTANCE_PASSWORD', '') }}"
$TLS_PROFILE
$CONNECT_TIMEOUT_PROFILE
      threads: 4
YAML

run_dbt() {
  "$DBT_BIN" "$@" \
    --project-dir "$PROJECT_DIR" \
    --profiles-dir "$TMP_DIR" \
    --target-path "$TMP_DIR/target" \
    --log-path "$TMP_DIR/logs"
}

echo "Acceptance schema: $SCHEMA"
run_dbt debug
run_dbt seed --full-refresh
run_dbt run
run_dbt test
run_dbt source freshness
"${PYTHON:-python3}" - "$TMP_DIR/target/sources.json" <<'PY'
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

with Path(sys.argv[1]).open(encoding="utf-8") as source_file:
    results = {
        item["unique_id"].rsplit(".", 1)[-1]: item
        for item in json.load(source_file)["results"]
    }
assert set(results) == {"orders_seed", "orders_seed_by_field", "orders_seed_by_metadata"}, results
assert all(item["status"] == "Pass" for item in results.values()), results
assert results["orders_seed_by_field"]["max_loaded_at"] == "2026-01-02T00:00:00Z"
metadata = results["orders_seed_by_metadata"]
observed = datetime.fromisoformat(metadata["snapshotted_at"].replace("Z", "+00:00"))
loaded = datetime.fromisoformat(metadata["max_loaded_at"].replace("Z", "+00:00"))
assert timedelta(seconds=-5) <= observed - loaded < timedelta(days=1), metadata
print("Verified query, filtered field, and warehouse metadata freshness.")
PY
run_dbt snapshot
# A second snapshot exercises the PRIMARY KEY upsert path on an existing target.
run_dbt snapshot
# A second run exercises relation discovery and the existing incremental target.
run_dbt run --select orders_incremental
run_dbt build --select orders_incremental+
run_dbt docs generate

echo "Acceptance artifacts: $TMP_DIR/target (temporary; set KEEP_ACCEPTANCE_ARTIFACTS=1 to retain)"
if [[ "${KEEP_ACCEPTANCE_ARTIFACTS:-0}" == "1" ]]; then
  ARTIFACT_DIR="$PROJECT_DIR/acceptance-artifacts-$SCHEMA"
  mv "$TMP_DIR/target" "$ARTIFACT_DIR"
  mv "$TMP_DIR/logs" "$ARTIFACT_DIR-logs"
  echo "Retained $ARTIFACT_DIR"
fi
