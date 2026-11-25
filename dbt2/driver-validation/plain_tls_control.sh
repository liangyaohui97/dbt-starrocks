#!/usr/bin/env bash
# Control: prove go-sql-driver tls=preferred falls back to plaintext when TLS is absent.
set -euo pipefail
HERE=$(cd -- "$(dirname -- "$0")" && pwd)
ROOT=$(git -C "$HERE" rev-parse --show-toplevel)
cd "$ROOT"
VENV="$HERE/.venv"
ARTIFACTS="$HERE/artifacts"
IMAGE='mysql@sha256:4bc6bc963e6d8443453676cae56536f4b8156d78bae03c0145cbe47c2aad73bb'
NAME="dbt2-adbc-mysql-plain-$$"
PORT=$(printenv VALIDATION_PLAIN_MYSQL_PORT || true)
if [ -z "$PORT" ]; then PORT=19031; fi
MYSQL_TEST_PASSWORD={{SECRET_jfub2zyj}}
mkdir -p "$ARTIFACTS"
docker rm -f "$NAME" >/dev/null 2>&1 || true
printf '%s\n' "docker pull $IMAGE" "docker run -d --rm --name $NAME -p 127.0.0.1:$PORT:3306 -e MYSQL_ROOT_PASSWORD=<redacted> $IMAGE --skip-ssl" >>"$ARTIFACTS/commands.txt"
docker pull --platform linux/amd64 "$IMAGE" >"$ARTIFACTS/plain-mysql-pull.txt" 2>&1
docker image inspect "$IMAGE" >"$ARTIFACTS/plain-mysql-image.json"
docker run -d --rm --platform linux/amd64 --name "$NAME" -p "127.0.0.1:$PORT:3306" \
  -e "MYSQL_ROOT_PASSWORD=$MYSQL_TEST_PASSWORD" "$IMAGE" --skip-ssl \
  >"$ARTIFACTS/plain-mysql-container-id.txt"
cleanup() {
  local code=$?
  docker rm -f "$NAME" >/dev/null 2>&1 || true
  printf 'cleanup: stopped and removed plaintext MySQL control %s\n' "$NAME" >>"$ARTIFACTS/commands.txt"
  exit "$code"
}
trap cleanup EXIT INT TERM
export ADBC_DRIVER_LIBRARY="$HERE/.cache/driver/libadbc_driver_mysql.dylib"
export MYSQL_TEST_PASSWORD
export VALIDATION_PLAIN_MYSQL_PORT="$PORT"
export ADBC_TEST_ARTIFACTS="$ARTIFACTS"
"$VENV/bin/python" - <<'PY'
import json, os, time, urllib.parse
from pathlib import Path
import pymysql
from adbc_driver_manager import dbapi
password = os.environ["MYSQL_TEST_PASSWORD"]
port = int(os.environ["VALIDATION_PLAIN_MYSQL_PORT"])
deadline = time.monotonic() + 90
while True:
    try:
        conn = pymysql.connect(host="127.0.0.1", port=port, user="root", password=password,
                               connect_timeout=2, read_timeout=3, autocommit=True)
        with conn.cursor() as cur:
            cur.execute("SELECT VERSION()")
            version = cur.fetchone()[0]
            cur.execute("SHOW STATUS LIKE 'Ssl_cipher'")
            baseline_status = cur.fetchall()
        conn.close()
        break
    except Exception:
        if time.monotonic() > deadline:
            raise
        time.sleep(2)
results = {
    "image": "mysql@sha256:4bc6bc963e6d8443453676cae56536f4b8156d78bae03c0145cbe47c2aad73bb",
    "server_args": ["--skip-ssl"], "version": version,
    "baseline_ssl_status": baseline_status, "probes": {},
}
for mode in ("preferred", "true"):
    uri = f"mysql://root:{urllib.parse.quote(password, safe='')}@127.0.0.1:{port}/mysql?tls={mode}"
    try:
        conn = dbapi.connect(driver=os.environ["ADBC_DRIVER_LIBRARY"],
                             db_kwargs={"uri": uri}, autocommit=True)
        rows = conn.execute("SELECT VERSION() AS version").fetch_arrow_table().to_pylist()
        status = conn.execute("SHOW STATUS LIKE 'Ssl_cipher'").fetch_arrow_table().to_pylist()
        conn.close()
        results["probes"][mode] = {"connected": True, "rows": rows, "ssl_status": status}
    except Exception as exc:
        results["probes"][mode] = {"connected": False, "type": type(exc).__name__, "message": str(exc)}
Path(os.environ["ADBC_TEST_ARTIFACTS"], "plain-mysql-tls-fallback.json").write_text(json.dumps(results, indent=2) + "\n")
print(json.dumps(results, indent=2))
PY
