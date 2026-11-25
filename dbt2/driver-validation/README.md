# MySQL ADBC × StarRocks driver validation

This directory is a self-contained compatibility probe for the **community ADBC MySQL driver** and a disposable **StarRocks 4.1.8** instance. It does not modify dbt, adapter, Rust, or macro source.

The concise findings are in [REPORT.md](REPORT.md); complete observations are in [results.json](results.json).

## Pinned inputs

| Input | Pin |
|---|---|
| StarRocks image | starrocks/allin1-ubuntu@sha256:9e529a11d3cfa878cf95b025376bb7cce06db56a9e3854537a33a52c7af568a4 (tag 4.1.8, latest stable at validation time) |
| Community MySQL ADBC driver | 0.8.0, installed with dbc==0.3.1 |
| Driver source provenance | d9b0313fbaab00dbf40774ae0490242f54aa4872, tag go/v0.8.0 |
| Python packages | [requirements.txt](requirements.txt) |
| Tested host | macOS arm64, Python 3.12, Docker Engine 29.4.0 on an 8 GiB Linux VM |

The prebuilt release library is tested. The source checkout is pinned to prove release/commit provenance; it is **not rebuilt locally**.

## Reproduce

Prerequisites: Docker with at least 4 GiB available (8 GiB recommended), Python 3.12, git, Java keytool, and network access.

~~~bash
bash dbt2/driver-validation/run.sh
~~~

The runner:

1. Creates a local virtual environment from [requirements.txt](requirements.txt).
2. Pins the ADBC driver source commit and installs mysql=0.8.0 with dbc.
3. Copies the installed shared library into .cache/driver/ and loads that exact path explicitly.
4. Pulls the StarRocks image by immutable digest.
5. Copies the image's FE/BE configuration, bounds FE heap to 2 GiB and BE memory to 50%, and generates a disposable TLS keystore.
6. Starts an all-in-one StarRocks container, exposes only loopback ports 19030 (MySQL) and 18030 (HTTP), and waits for a live backend.
7. Runs [validate.py](validate.py), writes [results.json](results.json) and [REPORT.md](REPORT.md), then stops/removes the container.

Generated logs, command history, image/container inspection, package freeze, certificate, and source hashes are under artifacts/ (git-ignored). The exact executed command list is [artifacts/commands.txt](artifacts/commands.txt).

### Controls

| Variable | Default | Purpose |
|---|---:|---|
| RUN_TLS | 1 | Set 0 to skip StarRocks TLS setup; TLS server probes remain UNKNOWN |
| RUN_PLAIN_TLS_CONTROL | 1 | Run the pinned MySQL 5.7 --skip-ssl control for tls=preferred fallback |
| KEEP_CONTAINER | 0 | Set 1 only for debugging; remove the named container manually |
| VALIDATION_MYSQL_PORT | 19030 | Host loopback MySQL port |
| VALIDATION_HTTP_PORT | 18030 | Host loopback HTTP port |
| VALIDATION_DATABASE | dbt2_driver_validation | Disposable schema name |
| STARROCKS_IMAGE_REF | pinned digest | Explicit image override |
| ADBC_MYSQL_VERSION | 0.8.0 | Explicit driver release override |
| ADBC_MYSQL_COMMIT | d9b0313… | Explicit source commit override |

Exit codes: 0 = every check passed; 1 = at least one failure; 2 = no failure but at least one UNKNOWN.

## Checks

- MySQL protocol connection; VERSION() and CURRENT_VERSION(); ADBC driver info; live FE/BE.
- CREATE/INSERT/SELECT, single-row parameter binding, multi-row prepared INSERT, repeated named placeholders, Arrow RecordBatch parameter binding, DBAPI executemany, UPDATE/DELETE, and CTAS.
- Exact seed-loader escaping policy: doubled quotes/backslashes; CR/LF/TAB/NUL/CTRL-Z escapes; booleans, NULL, numerics, quoted decimal/date/datetime; Unicode; PyMySQL and ADBC round-trips.
- Bound information_schema.tables and information_schema.columns queries; ADBC GetObjects.
- StarRocks and ADBC probes for BIGINT, 128-bit LARGEINT, DECIMAL(38,10), DATETIME(6), JSON, ARRAY, STRUCT, and MAP, including a NULL row.
- Default multi-statement rejection; opt-in multiStatements=true; first-result/nextset() behavior; DDL+DML script side effects.
- Statement- and connection-level cancellation of SELECT SLEEP(8).
- Structured SQL and authentication errors, plus connection reuse.
- Verified TLS using a self-signed localhost certificate trusted through SSL_CERT_FILE; exact URI option probes for tls=true, tls=skip-verify, tls=preferred, tls=<custom-name>, ssl_ca, ssl_cert, ssl_key, tls_ca, and sslrootcert; untrusted-CA rejection; MySQL 5.7 --skip-ssl fallback control via [plain_tls_control.sh](plain_tls_control.sh).

Every check begins as **UNKNOWN**. A type is only tested through ADBC if an independent PyMySQL baseline proves that StarRocks supports the value. A missing result is never counted as success.

## Scope limits

- This validates the database/driver boundary, not a dbt-core 2.0 adapter or dbt run/test.
- Cancellation is tested through the Python ADBC manager, not dbt's interruption machinery.
- Complex StarRocks values may be returned as text instead of native nested Arrow.
- The TLS certificate is disposable and self-signed; production PKI, client certificates, and forced-secure-transport rejection are not tested.
- No URI-level custom-CA option is exposed. Profile ssl_ca cannot be passed directly; use a Go-trusted root mechanism such as SSL_CERT_FILE, tls=skip-verify, or a driver change to register a TLS config. tls=preferred is compatible with non-TLS servers but permits insecure plaintext fallback.
- dbc uses its normal per-user ADBC driver installation directory. The tested library is copied under this directory and loaded by absolute path.
