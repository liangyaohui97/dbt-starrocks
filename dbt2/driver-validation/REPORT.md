# Community MySQL ADBC driver × StarRocks validation

Generated: 2026-11-25T11:13:27.895717+00:00

## Result

**PASS 53 / FAIL 9 / UNKNOWN 0.** A missing observation is UNKNOWN, never success.

Verdict: usable for literal SQL and Arrow reads, but not a drop-in path for Core v2's default bind-parameter seed loader on StarRocks 4.1.8.

## Key findings

- Qmark/Arrow/executemany DML probes failed with StarRocks Error 1295 (HY000): This command is not supported in the prepared statement protocol yet. This includes multi-row INSERT, Arrow RecordBatch bind, UPDATE ?, and executemany. Named : placeholders fail earlier with Error 1064.
- A macro-side literal loader is viable: one three-row literal INSERT, repeated single-row literal INSERTs, literal UPDATE/DELETE, and CTAS all passed.
- A fresh connection recovers after a failed bind; the failed connection itself is left unusable.
- Arrow reads preserve BIGINT, LARGEINT (as string), DECIMAL (as decimal256(40,10)), DATETIME (timestamp[s]), JSON, ARRAY, STRUCT, and MAP. JSON/ARRAY/STRUCT/MAP are strings, not native nested Arrow.
- Multi-statement behavior is unsafe for a generic adapter: default mode corrupts the connection; opt-in multiStatements=true hits commands out of sync. executescript with DDL+DML did apply both statements.
- Cancellation is ineffective in this probe: statement and connection adbc_cancel() returned immediately, but calibrated 6–7 second queries completed successfully.
- TLS works with tls=true plus a CA trusted through SSL_CERT_FILE, or tls=skip-verify. tls=preferred negotiates TLS when advertised and falls back to plaintext otherwise; it is not secure fallback. No URI custom-CA option is exposed: ssl_ca, ssl_cert, ssl_key, tls_ca, and sslrootcert are not TLS options. A custom tls=<name> requires mysql.RegisterTLSConfig inside the Go driver process, which ADBC 0.8.0 does not expose.

## Exact tested identities

| Component | Observed identity |
|---|---|
| StarRocks image | starrocks/allin1-ubuntu@sha256:9e529a11d3cfa878cf95b025376bb7cce06db56a9e3854537a33a52c7af568a4 |
| Image ID / digests | sha256:9e529a11d3cfa878cf95b025376bb7cce06db56a9e3854537a33a52c7af568a4; ['starrocks/allin1-ubuntu@sha256:9e529a11d3cfa878cf95b025376bb7cce06db56a9e3854537a33a52c7af568a4'] |
| ADBC MySQL release | 0.8.0 |
| Source commit / describe | d9b0313fbaab00dbf40774ae0490242f54aa4872 / go/v0.8.0 |
| Driver library tested | /Users/liangyaohui/Documents/workspace/dbt-starrocks/.agents/worktrees/dsh-fb9f8e0d-20af/dbt2/driver-validation/.cache/driver/libadbc_driver_mysql.dylib |
| Driver library SHA-256 | 83dbef062949bf17cb059c052b4af337395fdb4c975401d87bd71f773091ebcc |
| dbc manifest / installed library | /Users/liangyaohui/Library/Application Support/ADBC/Drivers/mysql.toml |
| Driver build strings | ['v0.8.0', 'go1.27.4', 'v1.2.0', 'v1.3.0', 'v1.13.0', 'v18.8.0', 'v0.25.0', 'v5.0.3', 'v2.3.0', 'v1.2.4'] |
| ADBC manager / PyArrow / PyMySQL | {'adbc-driver-manager': '1.13.0', 'dbc': '0.3.1', 'pyarrow': '23.0.1', 'PyMySQL': '1.1.2'} |
| Python | 3.12.2 (main, Apr  5 2024, 23:26:37) [Clang 14.0.0 (clang-1400.0.29.202)] |
| Host platform | macOS-26.6.2-arm64-arm-64bit |
| Docker client/server | 29.4.0|29.4.0|arm64|linux |

The prebuilt release library was used; the source checkout was pinned only to establish provenance. It was not rebuilt locally.

## Test matrix

| Status | Check | Area | Observation |
|---|---|---|---|
| PASS | environment.capture | environment | Versions, immutable image identity, source commit, and driver digest captured |
| PASS | setup.clean_tables | setup | Disposable validation tables reset through PyMySQL |
| PASS | connection.mysql_protocol | connection | MySQL protocol connection returned a row |
| PASS | connection.version_functions | connection | Both StarRocks version functions returned values |
| PASS | connection.adbc_driver_info | connection | ADBC driver/vendor metadata available |
| PASS | server.frontends | server | StarRocks frontend identity captured |
| PASS | server.backends | server | At least one StarRocks backend is alive |
| PASS | sql.create_insert_select | CRUD | DDL, INSERT, and SELECT succeeded |
| FAIL | sql.parameter_binding | CRUD | Expected: Arrow-bound DBAPI parameters updated the expected row; observed: NOT_IMPLEMENTED: [MySQL] failed to create record reader: failed to execute query: Error 1295 (HY000): This command is not supported in the prepared statement protocol yet. SQLSTATE: HY000 |
| FAIL | sql.parameterized_insert_multirow | CRUD | Expected: One prepared INSERT bound four positional parameters across two rows; observed: NOT_IMPLEMENTED: [MySQL] failed to create record reader: failed to execute query: Error 1295 (HY000): This command is not supported in the prepared statement protocol yet. SQLSTATE: HY000 |
| FAIL | sql.parameterized_insert_arrow_batch | CRUD | Expected: A bound Arrow record batch inserted all three rows; observed: NOT_IMPLEMENTED: [MySQL] failed to create record reader: failed to execute query: Error 1295 (HY000): This command is not supported in the prepared statement protocol yet. SQLSTATE: HY000 |
| FAIL | sql.parameterized_insert_named_repeated | CRUD | Expected: Named parameters repeated in one prepared INSERT were bound; observed: INVALID_ARGUMENT: [MySQL] failed to prepare statement: Error 1064 (HY000): Getting syntax error at line 1, column 39. Detail message: Unexpected input ':', the most similar input is {a legal identifier}.. SQLSTATE: HY000 |
| FAIL | sql.executemany_insert | CRUD | Expected: DBAPI executemany inserted both parameter sets; observed: NOT_IMPLEMENTED: [MySQL] failed to prepare statement: Error 1295 (HY000): This command is not supported in the prepared statement protocol yet. SQLSTATE: HY000 |
| PASS | sql.literal_insert_multirow_control | CRUD | Control: a three-row literal INSERT succeeded without bind parameters |
| PASS | sql.literal_insert_repeated_control | CRUD | Control: repeated literal INSERTs succeeded on one connection |
| PASS | sql.fresh_connection_after_failed_bind | CRUD | A fresh connection recovers after a failed prepared bind |
| PASS | sql.update_delete | CRUD | UPDATE and DELETE returned the expected remaining row |
| PASS | sql.ctas | CRUD | CREATE TABLE AS SELECT preserved the row |
| PASS | escape.default_sql_mode_guard | escaping | Default sql_mode does not contain NO_BACKSLASH_ESCAPES |
| PASS | escape.pymysql_roundtrip | escaping | PyMySQL baseline round-tripped quotes, backslashes, controls, Unicode, decimal, date, datetime, booleans, and NULL |
| PASS | escape.adbc_roundtrip | escaping | ADBC literal execute/read round-tripped the exact same escaping policy |
| PASS | metadata.information_schema_tables | metadata | Bound information_schema.tables query found the CRUD tables |
| PASS | metadata.information_schema_columns | metadata | Bound information_schema.columns query returned ordered columns |
| PASS | metadata.adbc_get_objects | metadata | ADBC GetObjects metadata endpoint returned Arrow data |
| PASS | type.bigint.starrocks | Arrow mappings | StarRocks stored and returned the value |
| PASS | type.bigint.adbc | Arrow mappings | Arrow int64; value and NULL preserved |
| PASS | type.largeint.starrocks | Arrow mappings | StarRocks stored and returned the value |
| PASS | type.largeint.adbc | Arrow mappings | Arrow string; value and NULL preserved; 128-bit integer exposed as text |
| PASS | type.decimal.starrocks | Arrow mappings | StarRocks stored and returned the value |
| PASS | type.decimal.adbc | Arrow mappings | Arrow decimal256(40, 10); value and NULL preserved; precision widened from 38 to 40 |
| PASS | type.datetime.starrocks | Arrow mappings | StarRocks stored and returned the value |
| PASS | type.datetime.adbc | Arrow mappings | Arrow timestamp[s]; value and NULL preserved |
| PASS | type.json.starrocks | Arrow mappings | StarRocks stored and returned the value |
| PASS | type.json.adbc | Arrow mappings | Arrow string; value and NULL preserved |
| PASS | type.array.starrocks | Arrow mappings | StarRocks stored and returned the value |
| PASS | type.array.adbc | Arrow mappings | Arrow string; value and NULL preserved; textual fallback, not native nested Arrow |
| PASS | type.struct.starrocks | Arrow mappings | StarRocks stored and returned the value |
| PASS | type.struct.adbc | Arrow mappings | Arrow string; value and NULL preserved; textual fallback, not native nested Arrow |
| PASS | type.map.starrocks | Arrow mappings | StarRocks stored and returned the value |
| PASS | type.map.adbc | Arrow mappings | Arrow string; value and NULL preserved; textual fallback, not native nested Arrow |
| FAIL | multi_statement.default_rejects | multi-statement | Expected: Multiple statements are rejected by default and the connection remains usable; observed: IO: [MySQL] failed to prepare statement: driver: bad connection |
| FAIL | multi_statement.enabled_first_result | multi-statement | Expected: Opt-in executes statements; DBAPI exposes the first result and no nextset; observed: IO: [MySQL] failed to create record reader: failed to execute query: commands out of sync. You can't run this command now |
| PASS | multi_statement.script_side_effects | multi-statement | DDL and DML in one script both took effect |
| PASS | error.missing_table | errors | Server SQL error surfaced as an ADBC Error; connection remained usable |
| PASS | error.authentication | errors | Authentication failure surfaced as an ADBC Error |
| PASS | cancel.sleep_control | cancellation | StarRocks SLEEP(0.1) returned in about 0.01s; it is not a usable delay primitive |
| FAIL | cancel.statement | cancellation | Cancellation returned but the query completed successfully |
| FAIL | cancel.connection | cancellation | Cancellation returned but the query completed successfully |
| PASS | tls.mysql_protocol | TLS | tls=true completed a verified TLS handshake and query using the test CA |
| PASS | tls.untrusted_ca_rejected | TLS | The same self-signed server certificate was rejected without the test CA |
| PASS | tls.skip_verify | TLS | tls=skip-verify is recognized |
| PASS | tls.preferred_tls_server | TLS | tls=preferred connects when the server advertises TLS (without certificate verification) |
| PASS | tls.custom_config_unregistered | TLS | A custom TLS config name cannot be used unless registered inside the Go driver process |
| PASS | tls.ssl_ca_unrecognized | TLS | ssl_ca is not a recognized go-sql-driver option |
| PASS | tls.ssl_cert_unrecognized | TLS | ssl_cert is not a recognized go-sql-driver option |
| PASS | tls.ssl_key_unrecognized | TLS | ssl_key is not a recognized go-sql-driver option |
| PASS | tls.tls_ca_unrecognized | TLS | tls_ca is not a recognized go-sql-driver option |
| PASS | tls.sslrootcert_unrecognized | TLS | sslrootcert is not a recognized go-sql-driver option |
| PASS | tls.native_ssl_params_unrecognized | TLS | The native ssl_ca/ssl_cert/ssl_key URI parameter set is rejected; individual ssl_* options are unrecognized |
| PASS | tls.preferred_plaintext_fallback | TLS | tls=preferred falls back to plaintext when TLS is not advertised |
| PASS | tls.true_plaintext_rejected | TLS | tls=true correctly refuses a server that does not support TLS |
| PASS | tls.server_cipher_status | TLS | StarRocks does not expose a cipher row here; TLS proof uses handshake/CA controls |

## Arrow mappings

| StarRocks type | StarRocks baseline | ADBC | Exact Arrow / value evidence |
|---|---|---|---|
| BIGINT | PASS | PASS | id: int32;   -- field metadata --;   sql.column_name: 'id';   sql.database_type_name: 'INT'; v: int64;   -- field metadata --;   sql.column_name: 'v';   sql.database_type_name: 'BIGINT'; native_nested=False |
| LARGEINT | PASS | PASS | id: int32;   -- field metadata --;   sql.column_name: 'id';   sql.database_type_name: 'INT'; v: string;   -- field metadata --;   sql.column_name: 'v';   sql.database_type_name: 'CHAR'; native_nested=False |
| DECIMAL | PASS | PASS | id: int32;   -- field metadata --;   sql.column_name: 'id';   sql.database_type_name: 'INT'; v: decimal256(40, 10);   -- field metadata --;   sql.column_name: 'v';   sql.database_type_name: 'DECIMAL';   sql.precision: '40';   sql.scale: '10'; native_nested=False |
| DATETIME | PASS | PASS | id: int32;   -- field metadata --;   sql.column_name: 'id';   sql.database_type_name: 'INT'; v: timestamp[s];   -- field metadata --;   sql.column_name: 'v';   sql.database_type_name: 'DATETIME';   sql.fractional_seconds_precision: '0'; native_nested=False |
| JSON | PASS | PASS | id: int32;   -- field metadata --;   sql.column_name: 'id';   sql.database_type_name: 'INT'; v: string;   -- field metadata --;   sql.column_name: 'v';   sql.database_type_name: 'CHAR'; native_nested=False |
| ARRAY | PASS | PASS | id: int32;   -- field metadata --;   sql.column_name: 'id';   sql.database_type_name: 'INT'; v: string;   -- field metadata --;   sql.column_name: 'v';   sql.database_type_name: 'CHAR'; native_nested=False |
| STRUCT | PASS | PASS | id: int32;   -- field metadata --;   sql.column_name: 'id';   sql.database_type_name: 'INT'; v: string;   -- field metadata --;   sql.column_name: 'v';   sql.database_type_name: 'CHAR'; native_nested=False |
| MAP | PASS | PASS | id: int32;   -- field metadata --;   sql.column_name: 'id';   sql.database_type_name: 'INT'; v: string;   -- field metadata --;   sql.column_name: 'v';   sql.database_type_name: 'CHAR'; native_nested=False |

## Multi-statement, cancellation, errors, and TLS

### multi-statement

- **FAIL multi_statement.default_rejects** — Multiple statements are rejected by default and the connection remains usable
  - Command: SELECT 1 AS a; SELECT 2 AS b (default URI)
  - Evidence: {"type": "OperationalError", "message": "IO: [MySQL] failed to prepare statement: driver: bad connection", "status_code": 10, "vendor_code": "None", "sqlstate": "None"}
- **FAIL multi_statement.enabled_first_result** — Opt-in executes statements; DBAPI exposes the first result and no nextset
  - Command: SELECT 1 AS a; SELECT 2 AS b (?multiStatements=true)
  - Evidence: {"type": "OperationalError", "message": "IO: [MySQL] failed to create record reader: failed to execute query: commands out of sync. You can't run this command now", "status_code": 10, "vendor_code": "None", "sqlstate": "None"}
- **PASS multi_statement.script_side_effects** — DDL and DML in one script both took effect
  - Command: executescript(CREATE TABLE ...; INSERT ...) with multiStatements=true
  - Evidence: {"script": "CREATE TABLE dbt2_dv_script_probe (id INT) DUPLICATE KEY(id) DISTRIBUTED BY HASH(id) BUCKETS 1 PROPERTIES (\"replication_num\" = \"1\"); INSERT INTO dbt2_dv_script_probe VALUES (7);", "rows": [{"id": 7}]}

### cancellation

- **PASS cancel.sleep_control** — StarRocks SLEEP(0.1) returned in about 0.01s; it is not a usable delay primitive
  - Command: SELECT SLEEP(0.1) (PyMySQL)
  - Evidence: {"elapsed_seconds": 0.005166707909666002}
- **FAIL cancel.statement** — Cancellation returned but the query completed successfully
  - Command: SELECT SUM(a.v * b.v) AS total FROM dbt2_dv_cancel_probe a CROSS JOIN dbt2_dv_cancel_probe b; statement.adbc_cancel() after 0.5s
  - Evidence: {"baseline_sql": "SELECT SUM(a.v * b.v) AS total FROM dbt2_dv_cancel_probe a CROSS JOIN dbt2_dv_cancel_probe b", "baseline_elapsed_seconds": 0.03031945799011737, "target_seconds": 60.0, "cancel_call": "returned", "cancel_call_seconds": 3.058300353586674e-05, "rows": [{"total": 8287713987921}], "elapsed_seconds": 7.101858624955639, "query_thread_finished": true}
- **FAIL cancel.connection** — Cancellation returned but the query completed successfully
  - Command: SELECT SUM(a.v * b.v) AS total FROM dbt2_dv_cancel_probe a CROSS JOIN dbt2_dv_cancel_probe b; connection.adbc_cancel() after 0.5s
  - Evidence: {"baseline_sql": "SELECT SUM(a.v * b.v) AS total FROM dbt2_dv_cancel_probe a CROSS JOIN dbt2_dv_cancel_probe b", "baseline_elapsed_seconds": 0.022196208010427654, "target_seconds": 60.0, "cancel_call": "returned", "cancel_call_seconds": 2.37500062212348e-05, "rows": [{"total": 8287713987921}], "elapsed_seconds": 6.190753708942793, "query_thread_finished": true}

### errors

- **PASS error.missing_table** — Server SQL error surfaced as an ADBC Error; connection remained usable
  - Command: SELECT * FROM dbt2_dv_table_that_does_not_exist
  - Evidence: {"error": {"type": "ProgrammingError", "message": "INVALID_ARGUMENT: [MySQL] failed to prepare statement: Error 5502 (42602): Getting analyzing error. Detail message: Unknown table 'dbt2_driver_validation.dbt2_dv_table_that_does_not_exist'.. SQLSTATE: 42602", "status_code": 5, "vendor_code": "None", "sqlstate": 42602}, "connection_reusable": [{"ok": 1}]}
- **PASS error.authentication** — Authentication failure surfaced as an ADBC Error
  - Command: ADBC connect with root:<redacted>
  - Evidence: {"type": "ProgrammingError", "message": "UNAUTHENTICATED: [MySQL] failed to ping database: Error 1045 (28000): Access denied for user 'root' (using password: YES). SQLSTATE: 28000", "status_code": 13, "vendor_code": "None", "sqlstate": 28000}

### TLS

- **PASS tls.mysql_protocol** — tls=true completed a verified TLS handshake and query using the test CA
  - Command: ADBC connect mysql://root@127.0.0.1:19030/dbt2_driver_validation?tls=true; SSL_CERT_FILE=/Users/liangyaohui/Documents/workspace/dbt-starrocks/.agents/worktrees/dsh-fb9f8e0d-20af/dbt2/driver-validation/artifacts/tls/starrocks.crt; SELECT 1
  - Evidence: {"result": {"connected": true, "rows": [{"ok": 1}], "exit_code": 0}, "ca_sha256": "3d681ad8003b1a1ded09acb9a216f588fcb6b1e5e9d894db4ea747536d37d51f", "certificate_verification": "Go system roots with SSL_CERT_FILE"}
- **PASS tls.untrusted_ca_rejected** — The same self-signed server certificate was rejected without the test CA
  - Command: ADBC connect mysql://root@127.0.0.1:19030/dbt2_driver_validation?tls=true; SSL_CERT_FILE unset
  - Evidence: {"connected": false, "type": "OperationalError", "message": "IO: [MySQL] failed to ping database: tls: failed to verify certificate: x509: certificate signed by unknown authority", "exit_code": 0}
- **PASS tls.skip_verify** — tls=skip-verify is recognized
  - Command: ADBC connect mysql://...?tls=skip-verify; SSL_CERT_FILE unset
  - Evidence: {"connected": true, "rows": [{"ok": 1}], "exit_code": 0}
- **PASS tls.preferred_tls_server** — tls=preferred connects when the server advertises TLS (without certificate verification)
  - Command: ADBC connect mysql://...?tls=preferred against TLS-enabled StarRocks; SSL_CERT_FILE unset
  - Evidence: {"connected": true, "rows": [{"ok": 1}], "exit_code": 0}
- **PASS tls.custom_config_unregistered** — A custom TLS config name cannot be used unless registered inside the Go driver process
  - Command: ADBC connect mysql://...?tls=starrocks-test-ca (no RegisterTLSConfig call)
  - Evidence: {"connected": false, "type": "ProgrammingError", "message": "INVALID_ARGUMENT: [MySQL] failed to create database: failed to parse DSN for UTC settings: invalid value / unknown config name: starrocks-test-ca", "exit_code": 0}
- **PASS tls.ssl_ca_unrecognized** — ssl_ca is not a recognized go-sql-driver option
  - Command: ADBC connect mysql://root@127.0.0.1:19030/dbt2_driver_validation?ssl_ca=%2FUsers%2Fliangyaohui%2FDocuments%2Fworkspace%2Fdbt-starrocks%2F.agents%2Fworktrees%2Fdsh-fb9f8e0d-20af%2Fdbt2%2Fdriver-validation%2Fartifacts%2Ftls%2Fstarrocks.crt; SSL_CERT_FILE unset
  - Evidence: {"connected": false, "type": "ProgrammingError", "message": "INVALID_ARGUMENT: [MySQL] failed to ping database: Error 1064 (HY000): Getting syntax error at line 1, column 13. Detail message: Unexpected input '/', the most similar input is {a legal identifier}.. SQLSTATE: HY000", "exit_code": 0}
- **PASS tls.ssl_cert_unrecognized** — ssl_cert is not a recognized go-sql-driver option
  - Command: ADBC connect mysql://root@127.0.0.1:19030/dbt2_driver_validation?ssl_cert=/nonexistent/client.pem; SSL_CERT_FILE unset
  - Evidence: {"connected": false, "type": "ProgrammingError", "message": "INVALID_ARGUMENT: [MySQL] failed to create database: failed to parse DSN for UTC settings: invalid DSN: did you forget to escape a param value?", "exit_code": 0}
- **PASS tls.ssl_key_unrecognized** — ssl_key is not a recognized go-sql-driver option
  - Command: ADBC connect mysql://root@127.0.0.1:19030/dbt2_driver_validation?ssl_key=/nonexistent/client.pem; SSL_CERT_FILE unset
  - Evidence: {"connected": false, "type": "ProgrammingError", "message": "INVALID_ARGUMENT: [MySQL] failed to create database: failed to parse DSN for UTC settings: invalid DSN: did you forget to escape a param value?", "exit_code": 0}
- **PASS tls.tls_ca_unrecognized** — tls_ca is not a recognized go-sql-driver option
  - Command: ADBC connect mysql://root@127.0.0.1:19030/dbt2_driver_validation?tls_ca=/nonexistent/client.pem; SSL_CERT_FILE unset
  - Evidence: {"connected": false, "type": "ProgrammingError", "message": "INVALID_ARGUMENT: [MySQL] failed to create database: failed to parse DSN for UTC settings: invalid DSN: did you forget to escape a param value?", "exit_code": 0}
- **PASS tls.sslrootcert_unrecognized** — sslrootcert is not a recognized go-sql-driver option
  - Command: ADBC connect mysql://root@127.0.0.1:19030/dbt2_driver_validation?sslrootcert=/nonexistent/client.pem; SSL_CERT_FILE unset
  - Evidence: {"connected": false, "type": "ProgrammingError", "message": "INVALID_ARGUMENT: [MySQL] failed to create database: failed to parse DSN for UTC settings: invalid DSN: did you forget to escape a param value?", "exit_code": 0}
- **PASS tls.native_ssl_params_unrecognized** — The native ssl_ca/ssl_cert/ssl_key URI parameter set is rejected; individual ssl_* options are unrecognized
  - Command: ADBC connect mysql://...?tls=true&ssl_ca=<path>&ssl_cert=<path>&ssl_key=<path>; SSL_CERT_FILE unset
  - Evidence: {"connected": false, "type": "ProgrammingError", "message": "INVALID_ARGUMENT: [MySQL] failed to create database: failed to parse DSN for UTC settings: invalid DSN: did you forget to escape a param value?", "exit_code": 0}
- **PASS tls.preferred_plaintext_fallback** — tls=preferred falls back to plaintext when TLS is not advertised
  - Command: MySQL 5.7.44 --skip-ssl; ADBC connect mysql://...?tls=preferred
  - Evidence: {"image": "mysql@sha256:4bc6bc963e6d8443453676cae56536f4b8156d78bae03c0145cbe47c2aad73bb", "server_args": ["--skip-ssl"], "version": "5.7.44", "baseline_ssl_status": [["Ssl_cipher", ""]], "probes": {"preferred": {"connected": true, "rows": [{"version": "5.7.44"}], "ssl_status": [{"Variable_name": "Ssl_cipher", "Value": ""}]}, "true": {"connected": false, "type": "OperationalError", "message": "IO: [MySQL] failed to ping database: TLS requested but server does not support TLS"}}}
- **PASS tls.true_plaintext_rejected** — tls=true correctly refuses a server that does not support TLS
  - Command: MySQL 5.7.44 --skip-ssl; ADBC connect mysql://...?tls=true
  - Evidence: {"connected": false, "type": "OperationalError", "message": "IO: [MySQL] failed to ping database: TLS requested but server does not support TLS"}
- **PASS tls.server_cipher_status** — StarRocks does not expose a cipher row here; TLS proof uses handshake/CA controls
  - Command: SHOW STATUS LIKE 'Ssl_cipher' on cleartext connection
  - Evidence: {"rows": []}

## Live acceptance endpoint

- Container: dbt2-adbc-starrocks-29267
- Cleartext MySQL URI: mysql://root@127.0.0.1:19030/dbt2_driver_validation
- Verified TLS URI: mysql://root@127.0.0.1:19030/dbt2_driver_validation?tls=true
- TLS CA: /Users/liangyaohui/Documents/workspace/dbt-starrocks/.agents/worktrees/dsh-fb9f8e0d-20af/dbt2/driver-validation/artifacts/tls/starrocks.crt
- Tested driver library: /Users/liangyaohui/Documents/workspace/dbt-starrocks/.agents/worktrees/dsh-fb9f8e0d-20af/dbt2/driver-validation/.cache/driver/libadbc_driver_mysql.dylib
- Stop/remove: docker stop dbt2-adbc-starrocks-29267

## Reproduce

From the repository root:

~~~bash
bash dbt2/driver-validation/run.sh
~~~

Useful controls: RUN_TLS=0, KEEP_CONTAINER=1, VALIDATION_MYSQL_PORT=19030, VALIDATION_HTTP_PORT=18030. The script pins the image by digest and the driver release/source commit. It starts a disposable container, waits for a live backend, runs this harness, writes [results.json](results.json), and stops/removes the container on exit.

The exact runner command log is [commands.txt](artifacts/commands.txt); package versions are [pip-freeze.txt](artifacts/pip-freeze.txt); the full machine-readable evidence is [results.json](results.json).

## Source references

- [go-sql-driver/mysql v1.10.1 TLS options](https://github.com/go-sql-driver/mysql/blob/v1.10.1/README.md#tls)
- [ADBC MySQL source at d9b0313](https://github.com/adbc-drivers/mysql/tree/d9b0313fbaab00dbf40774ae0490242f54aa4872)
- [StarRocks SSL configuration](https://docs.starrocks.io/docs/administration/user_privs/ssl_authentication/)

## Adapter implications and limitations

- Core v2's default bind-parameter seed loader is blocked by StarRocks Error 1295. Use a literal-SQL loader/macro path or change the driver/server prepared-statement behavior before acceptance.
- Discard and reopen a connection after a failed bind; a fresh connection was verified to recover.
- The Rust/native auth layer must emit tls=true (with SSL_CERT_FILE or another trusted Go root mechanism) or tls=skip-verify. For local non-TLS compatibility, tls=preferred works but allows insecure plaintext fallback. Do not emit ssl_ca, ssl_cert, ssl_key, tls_ca, or sslrootcert; profile-driven custom CA requires a driver change or a process trust-store mechanism because registered TLS config names are not exposed.
- The DBAPI layer exposes one result set and nextset() is unsupported. A dbt adapter must either reject multi-statement SQL or split scripts itself; enabling multiStatements=true is not a substitute.
- Complex StarRocks types may arrive as strings rather than native nested Arrow. Confirm the exact mapping rows before promising nested Arrow or lossless DataFrame behavior.
- A 128-bit LARGEINT has no native signed Arrow integer type. Decimal or text is expected; verify precision and conversion policy in the adapter.
- StarRocks 4.1.8 rejected DATETIME(6) DDL in the baseline; the passing DATETIME probe is second precision.
- Cancellation was exercised through the Python ADBC manager's extension methods, not dbt's interruption path. dbt integration still needs its own test.
- TLS used a disposable self-signed certificate trusted through SSL_CERT_FILE; this is not a production PKI test.
- These are driver/database compatibility observations, not a dbt-core 2.0 adapter implementation or end-to-end dbt test.
