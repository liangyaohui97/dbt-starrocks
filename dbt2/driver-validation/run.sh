#!/usr/bin/env bash
# Reproduce the community MySQL ADBC driver validation against StarRocks.
set -euo pipefail

HERE=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
ROOT=$(git -C "$HERE" rev-parse --show-toplevel)
cd "$ROOT"

IMAGE_REF=${STARROCKS_IMAGE_REF:-starrocks/allin1-ubuntu@sha256:9e529a11d3cfa878cf95b025376bb7cce06db56a9e3854537a33a52c7af568a4}
DRIVER_VERSION=${ADBC_MYSQL_VERSION:-0.8.0}
DRIVER_COMMIT=${ADBC_MYSQL_COMMIT:-d9b0313fbaab00dbf40774ae0490242f54aa4872}
DATABASE=${VALIDATION_DATABASE:-dbt2_driver_validation}
MYSQL_PORT=${VALIDATION_MYSQL_PORT:-19030}
HTTP_PORT=${VALIDATION_HTTP_PORT:-18030}
RUN_TLS=${RUN_TLS:-1}
RUN_PLAIN_TLS_CONTROL=${RUN_PLAIN_TLS_CONTROL:-1}
KEEP_CONTAINER=${KEEP_CONTAINER:-0}
VENV="$HERE/.venv"
ARTIFACTS="$HERE/artifacts"
CACHE="$HERE/.cache"
SOURCE="$CACHE/adbc-mysql"
DRIVER_DIR="$CACHE/driver"
TLS_DIR="$ARTIFACTS/tls"
CONTAINER="dbt2-adbc-starrocks-$$"
PREP_CONTAINER="dbt2-adbc-starrocks-prep-$$"
FE_CONF_PATH=${STARROCKS_FE_CONF_PATH:-/data/deploy/starrocks/fe/conf/fe.conf}
BE_CONF_PATH=${STARROCKS_BE_CONF_PATH:-/data/deploy/starrocks/be/conf/be.conf}
STARTED=0

mkdir -p "$ARTIFACTS" "$CACHE" "$DRIVER_DIR" "$TLS_DIR"
: > "$ARTIFACTS/commands.txt"
command_log() {
  printf '%s\n' "$*" | tee -a "$ARTIFACTS/commands.txt"
}

cleanup() {
  local code=$?
  docker rm -f "$PREP_CONTAINER" >/dev/null 2>&1 || true
  if [[ "$STARTED" == "1" ]]; then
    docker logs "$CONTAINER" >"$ARTIFACTS/starrocks.log" 2>&1 || true
    if [[ "$KEEP_CONTAINER" != "1" ]]; then
      docker stop -t 10 "$CONTAINER" >/dev/null 2>&1 || true
      docker rm -f "$CONTAINER" >/dev/null 2>&1 || true
      printf 'cleanup: stopped and removed %s\n' "$CONTAINER" | tee -a "$ARTIFACTS/commands.txt"
    else
      printf 'KEEP_CONTAINER=1: left %s running; stop it with: docker stop %s\n' "$CONTAINER" "$CONTAINER" | tee -a "$ARTIFACTS/commands.txt"
    fi
  fi
  exit "$code"
}
trap cleanup EXIT INT TERM

command_log "# Driver validation $(date -u +%Y-%m-%dT%H:%M:%SZ)"
command_log "pwd: $ROOT"
command -v docker >/dev/null
command -v python3 >/dev/null
command_log "docker version"
docker version | tee "$ARTIFACTS/docker-version.txt"
command_log "docker pull $IMAGE_REF"
docker pull "$IMAGE_REF" | tee "$ARTIFACTS/docker-pull.txt"
docker image inspect "$IMAGE_REF" >"$ARTIFACTS/starrocks-image.json"

if [[ ! -x "$VENV/bin/python" ]]; then
  command_log "python3 -m venv $VENV"
  python3 -m venv "$VENV"
fi
command_log "$VENV/bin/python -m pip install -r $HERE/requirements.txt"
"$VENV/bin/python" -m pip install --disable-pip-version-check -r "$HERE/requirements.txt" | tee "$ARTIFACTS/pip-install.txt"
"$VENV/bin/python" -m pip freeze >"$ARTIFACTS/pip-freeze.txt"

if [[ ! -d "$SOURCE/.git" ]]; then
  command_log "git clone https://github.com/adbc-drivers/mysql.git $SOURCE"
  git clone https://github.com/adbc-drivers/mysql.git "$SOURCE"
fi
command_log "git -C $SOURCE checkout --detach $DRIVER_COMMIT"
git -C "$SOURCE" checkout --detach "$DRIVER_COMMIT"
ACTUAL_COMMIT=$(git -C "$SOURCE" rev-parse HEAD)
[[ "$ACTUAL_COMMIT" == "$DRIVER_COMMIT" ]] || { echo "source commit mismatch" >&2; exit 1; }
git -C "$SOURCE" describe --tags --always --dirty >"$ARTIFACTS/driver-source-tag.txt"
sha256sum "$SOURCE/go/go.mod" "$SOURCE/go/go.sum" >"$ARTIFACTS/driver-source-sha256.txt" 2>/dev/null || shasum -a 256 "$SOURCE/go/go.mod" "$SOURCE/go/go.sum" >"$ARTIFACTS/driver-source-sha256.txt"

command_log "$VENV/bin/dbc install mysql=$DRIVER_VERSION"
"$VENV/bin/dbc" install "mysql=$DRIVER_VERSION" | tee "$ARTIFACTS/dbc-install.txt"
"$VENV/bin/dbc" info "mysql" --json >"$ARTIFACTS/dbc-info.json"
DRIVER_LOCATION=$("$VENV/bin/dbc" list --level user --json | "$VENV/bin/python" -c 'import json,sys; d=json.load(sys.stdin); print(next(x["location"] for x in d["payload"]["drivers"] if x["driver"]=="mysql"))')
DRIVER_MANIFEST="$DRIVER_LOCATION/mysql.toml"
DRIVER_LIB=$("$VENV/bin/python" - "$DRIVER_MANIFEST" <<'PY'
import sys, tomllib
from pathlib import Path
manifest = Path(sys.argv[1])
with manifest.open('rb') as f:
    data = tomllib.load(f)
shared = data['Driver']['shared']
for key, value in shared.items():
    if key in ('macos_arm64', 'macos_x86_64', 'linux_arm64', 'linux_x86_64', 'windows_amd64', 'windows_arm64'):
        print(value)
        break
else:
    raise SystemExit('no shared library in driver manifest')
PY
)
[[ -f "$DRIVER_LIB" ]] || { echo "driver library not found: $DRIVER_LIB" >&2; exit 1; }
DRIVER_LIB_NAME=$(basename "$DRIVER_LIB")
cp "$DRIVER_LIB" "$DRIVER_DIR/$DRIVER_LIB_NAME"
sha256sum "$DRIVER_DIR/$DRIVER_LIB_NAME" >"$ARTIFACTS/driver-library-sha256.txt" 2>/dev/null || shasum -a 256 "$DRIVER_DIR/$DRIVER_LIB_NAME" >"$ARTIFACTS/driver-library-sha256.txt"

if [[ "$RUN_PLAIN_TLS_CONTROL" == "1" ]]; then
  command_log "bash $HERE/plain_tls_control.sh"
  bash "$HERE/plain_tls_control.sh" | tee "$ARTIFACTS/plain-mysql-tls-fallback.log"
fi

# Copy the pinned image's configuration and bound its memory use for an 8 GiB Docker VM.
command_log "docker create $PREP_CONTAINER; docker cp FE/BE configuration"
docker rm -f "$PREP_CONTAINER" >/dev/null 2>&1 || true
docker create --name "$PREP_CONTAINER" "$IMAGE_REF" >/dev/null
docker cp "$PREP_CONTAINER:$FE_CONF_PATH" "$TLS_DIR/fe.conf"
docker cp "$PREP_CONTAINER:$BE_CONF_PATH" "$TLS_DIR/be.conf"
"$VENV/bin/python" - "$TLS_DIR/fe.conf" "$TLS_DIR/be.conf" <<'PY'
from pathlib import Path
import sys
fe, be = map(Path, sys.argv[1:])
text = fe.read_text().replace('-Xmx8192m', '-Xmx2048m')
text += '\n# dbt2 driver-validation overrides\npriority_networks = 127.0.0.1/32\n'
fe.write_text(text)
be.write_text(be.read_text() + '\n# dbt2 driver-validation overrides\npriority_networks = 127.0.0.1/32\nmem_limit = 50%\n')
PY
MOUNTS=(-v "$TLS_DIR/fe.conf:$FE_CONF_PATH:ro" -v "$TLS_DIR/be.conf:$BE_CONF_PATH:ro")
TLS_URI=""
TLS_CA=""
if [[ "$RUN_TLS" == "1" ]]; then
  TLS_PASSWORD=changeit
  command_log "keytool -genkeypair -alias starrocks -keypass <redacted> -storepass <redacted> -keystore $TLS_DIR/starrocks.p12 -storetype PKCS12 -keyalg RSA -keysize 2048 -validity 2 -dname 'CN=localhost,O=dbt2 driver validation,C=US' -ext 'SAN=dns:localhost,ip:127.0.0.1'"
  rm -f "$TLS_DIR/starrocks.p12" "$TLS_DIR/starrocks.crt"
  keytool -genkeypair -alias starrocks -keypass "$TLS_PASSWORD" -storepass "$TLS_PASSWORD" \
    -keystore "$TLS_DIR/starrocks.p12" -storetype PKCS12 -keyalg RSA -keysize 2048 \
    -validity 2 -dname 'CN=localhost,O=dbt2 driver validation,C=US' \
    -ext 'SAN=dns:localhost,ip:127.0.0.1' >"$ARTIFACTS/keytool-genkey.txt" 2>&1
  keytool -exportcert -alias starrocks -keystore "$TLS_DIR/starrocks.p12" \
    -storepass "$TLS_PASSWORD" -rfc -file "$TLS_DIR/starrocks.crt" >"$ARTIFACTS/keytool-export.txt" 2>&1
  command_log "keytool -exportcert -alias starrocks -keystore $TLS_DIR/starrocks.p12 -storepass <redacted> -rfc -file $TLS_DIR/starrocks.crt"
  cat >>"$TLS_DIR/fe.conf" <<EOF

# dbt2 driver-validation: self-signed test TLS certificate
ssl_keystore_location = /data/deploy/starrocks/fe/conf/starrocks.p12
ssl_keystore_password = $TLS_PASSWORD
ssl_key_password = $TLS_PASSWORD
ssl_force_secure_transport = FALSE
EOF
  MOUNTS+=(-v "$TLS_DIR/starrocks.p12:/data/deploy/starrocks/fe/conf/starrocks.p12:ro")
  TLS_URI="mysql://root@127.0.0.1:$MYSQL_PORT/$DATABASE?tls=true"
  TLS_CA="$TLS_DIR/starrocks.crt"
fi

command_log "docker run -d --rm --name $CONTAINER -p 127.0.0.1:$MYSQL_PORT:9030 -p 127.0.0.1:$HTTP_PORT:8030 $IMAGE_REF"
docker run -d --rm --name "$CONTAINER" --label 'com.dbt2.validation=mysql-adbc-starrocks' \
  -p "127.0.0.1:$MYSQL_PORT:9030" -p "127.0.0.1:$HTTP_PORT:8030" "${MOUNTS[@]}" "$IMAGE_REF" | tee "$ARTIFACTS/container-id.txt"
STARTED=1
docker inspect "$CONTAINER" >"$ARTIFACTS/starrocks-container.json"

command_log "wait for StarRocks MySQL endpoint 127.0.0.1:$MYSQL_PORT and a live backend"
"$VENV/bin/python" - "$MYSQL_PORT" "$DATABASE" <<'PY'
import sys, time
import pymysql
port, database = int(sys.argv[1]), sys.argv[2]
deadline = time.monotonic() + 240
last = None
while time.monotonic() < deadline:
    try:
        with pymysql.connect(host='127.0.0.1', port=port, user='root', password='', connect_timeout=2, read_timeout=3, autocommit=True) as conn:
            with conn.cursor() as cur:
                cur.execute(f'CREATE DATABASE IF NOT EXISTS `{database}`')
                cur.execute('SHOW BACKENDS')
                rows = cur.fetchall()
                columns = [item[0] for item in cur.description]
                alive_index = next(i for i, name in enumerate(columns) if name.lower() == 'alive')
                if rows and any(str(row[alive_index]).lower() == 'true' for row in rows):
                    print('ready:', rows)
                    break
                last = rows
    except Exception as exc:
        last = repr(exc)
    time.sleep(2)
else:
    raise SystemExit(f'StarRocks did not become ready: {last}')
PY

export ADBC_DRIVER_LIBRARY="$DRIVER_DIR/$DRIVER_LIB_NAME"
export ADBC_TEST_URI="mysql://root@127.0.0.1:$MYSQL_PORT/$DATABASE"
export ADBC_TEST_PYMYSQL_URI="127.0.0.1:$MYSQL_PORT"
export ADBC_TEST_DATABASE="$DATABASE"
export ADBC_TEST_TLS_URI="$TLS_URI"
export ADBC_TEST_TLS_CA="$TLS_CA"
export ADBC_TEST_CONTAINER="$CONTAINER"
export ADBC_TEST_IMAGE_REF="$IMAGE_REF"
export ADBC_TEST_SOURCE_DIR="$SOURCE"
export ADBC_TEST_DRIVER_VERSION="$DRIVER_VERSION"
export ADBC_TEST_DRIVER_MANIFEST="$DRIVER_MANIFEST"
export ADBC_TEST_KEEP_CONTAINER="$KEEP_CONTAINER"
export ADBC_TEST_ARTIFACTS="$ARTIFACTS"
if [[ -n "$TLS_CA" ]]; then export SSL_CERT_FILE="$TLS_CA"; fi
command_log "$VENV/bin/python $HERE/validate.py --output $HERE/results.json --report $HERE/REPORT.md"
set +e
"$VENV/bin/python" "$HERE/validate.py" --output "$HERE/results.json" --report "$HERE/REPORT.md"
VALIDATION_CODE=$?
set -e
printf 'validation exit code: %s (0=all pass, 1=fail, 2=unknown)\n' "$VALIDATION_CODE"
sha256sum "$HERE/requirements.txt" "$HERE/README.md" "$HERE/run.sh" "$HERE/validate.py" "$HERE/plain_tls_control.sh" "$HERE/results.json" "$HERE/REPORT.md" >"$ARTIFACTS/validation-files-sha256.txt" 2>/dev/null || shasum -a 256 "$HERE/requirements.txt" "$HERE/README.md" "$HERE/run.sh" "$HERE/validate.py" "$HERE/plain_tls_control.sh" "$HERE/results.json" "$HERE/REPORT.md" >"$ARTIFACTS/validation-files-sha256.txt"
exit "$VALIDATION_CODE"
