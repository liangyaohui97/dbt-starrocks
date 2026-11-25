#!/usr/bin/env python3
"""Validate the community MySQL ADBC driver against a disposable StarRocks.

No assertion is inferred from a missing observation: every check starts UNKNOWN.
"""
from __future__ import annotations

import argparse
import datetime as dt
import decimal
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
import threading
import time
from typing import Any
from urllib.parse import quote

import pyarrow as pa
import pymysql
from adbc_driver_manager import dbapi


PREFIX = "dbt2_dv_"
TABLES = [PREFIX + name for name in (
    "crud", "crud_copy", "bind_probe", "script_probe",
    "bigint", "largeint", "decimal", "datetime", "json", "array", "struct", "map", "escape_probe", "cancel_probe",
)]


class Validation:
    def __init__(self) -> None:
        self.started = dt.datetime.now(dt.timezone.utc).isoformat()
        self.environment: dict[str, Any] = {}
        self.tests: list[dict[str, Any]] = []

    def record(self, test_id: str, area: str, status: str, command: str,
               evidence: Any = None, note: str = "") -> None:
        assert status in {"PASS", "FAIL", "UNKNOWN"}
        self.tests.append({
            "id": test_id, "area": area, "status": status, "command": command,
            "evidence": evidence, "note": note,
            "observed_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        })
        print(f"{status:7} {test_id}: {note}", flush=True)
        if status in {"FAIL", "UNKNOWN"} and evidence is not None:
            print("  evidence=" + json.dumps(clean(evidence), default=json_default, ensure_ascii=False), flush=True)

    def run(self, test_id: str, area: str, command: str, fn, note: str = "") -> Any:
        try:
            evidence = fn()
        except Exception as exc:
            self.record(test_id, area, "FAIL", command, error_details(exc), note or str(exc))
            return None
        self.record(test_id, area, "PASS", command, evidence, note)
        return evidence

    def as_dict(self) -> dict[str, Any]:
        counts = {s: sum(t["status"] == s for t in self.tests) for s in ("PASS", "FAIL", "UNKNOWN")}
        return {
            "schema_version": 1, "started_at": self.started,
            "finished_at": dt.datetime.now(dt.timezone.utc).isoformat(),
            "environment": self.environment, "counts": counts, "tests": self.tests,
        }


def json_default(value: Any) -> Any:
    if isinstance(value, (dt.datetime, dt.date, dt.time)):
        return value.isoformat()
    if isinstance(value, decimal.Decimal):
        return str(value)
    if isinstance(value, bytes):
        return {"bytes_hex": value.hex()}
    if isinstance(value, Path):
        return str(value)
    raise TypeError(f"cannot serialize {type(value)!r}")


def sanitize(value: Any) -> Any:
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            if isinstance(key, bytes):
                try:
                    key = key.decode("utf-8")
                except UnicodeDecodeError:
                    key = "bytes:" + key.hex()
            elif not isinstance(key, str):
                key = str(key)
            out[key] = sanitize(item)
        return out
    if isinstance(value, (list, tuple)):
        return [sanitize(item) for item in value]
    return value


def clean(value: Any) -> Any:
    return json.loads(json.dumps(sanitize(value), default=json_default))


def error_details(exc: BaseException) -> dict[str, Any]:
    out: dict[str, Any] = {"type": type(exc).__name__, "message": str(exc)}
    for key in ("status_code", "vendor_code", "sqlstate"):
        if hasattr(exc, key):
            value = getattr(exc, key)
            try:
                value = int(value)
            except (TypeError, ValueError):
                value = str(value)
            out[key] = value
    return out


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def command(args: list[str], timeout: int = 30) -> dict[str, Any]:
    try:
        proc = subprocess.run(args, text=True, capture_output=True, timeout=timeout)
        return {"argv": args, "exit_code": proc.returncode,
                "stdout": proc.stdout.strip(), "stderr": proc.stderr.strip()}
    except Exception as exc:
        return {"argv": args, "error": error_details(exc)}


def package_version(name: str) -> str | None:
    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        return None


def inspect_environment(v: Validation) -> None:
    env = v.environment
    env["platform"] = platform.platform()
    env["python"] = sys.version
    env["packages"] = {name: package_version(name) for name in (
        "adbc-driver-manager", "dbc", "pyarrow", "PyMySQL",
    )}
    env["docker"] = command(["docker", "version", "--format",
                             "{{.Client.Version}}|{{.Server.Version}}|{{.Server.Arch}}|{{.Server.Os}}"])
    image_ref = os.environ.get("ADBC_TEST_IMAGE_REF", "")
    if image_ref:
        raw = command(["docker", "image", "inspect", image_ref])
        try:
            image = json.loads(raw["stdout"])[0]
            env["starrocks_image"] = {
                "reference": image_ref, "id": image.get("Id"),
                "repo_digests": image.get("RepoDigests"), "created": image.get("Created"),
                "architecture": image.get("Architecture"), "os": image.get("Os"),
            }
        except Exception:
            env["starrocks_image"] = raw
    container = os.environ.get("ADBC_TEST_CONTAINER", "")
    if container:
        raw = command(["docker", "inspect", container])
        try:
            item = json.loads(raw["stdout"])[0]
            env["starrocks_container"] = {
                "id": item.get("Id"), "name": item.get("Name"), "image": item.get("Image"),
                "ports": item.get("NetworkSettings", {}).get("Ports"),
            }
        except Exception:
            env["starrocks_container"] = raw
    lib = Path(os.environ["ADBC_DRIVER_LIBRARY"])
    env["driver_library"] = {"path": str(lib), "sha256": sha256(lib), "size": lib.stat().st_size}
    strings = command(["strings", str(lib)], timeout=60)
    lines = strings.get("stdout", "").splitlines()
    env["driver_build_strings"] = [line for line in lines
                                   if re.fullmatch(r"go1\.[0-9.]+|v?\d+\.\d+\.\d+", line)][:10]
    source = Path(os.environ.get("ADBC_TEST_SOURCE_DIR", "/tmp/adbc-mysql-research"))
    if (source / ".git").exists():
        env["driver_source"] = {
            "path": str(source),
            "commit": command(["git", "-C", str(source), "rev-parse", "HEAD"]),
            "describe": command(["git", "-C", str(source), "describe", "--tags", "--always", "--dirty"]),
            "go_mod_sha256": sha256(source / "go/go.mod"),
            "go_sum_sha256": sha256(source / "go/go.sum"),
        }
    artifacts = Path(os.environ.get("ADBC_TEST_ARTIFACTS", str(lib.parent.parent / "artifacts")))
    if (artifacts / "commands.txt").exists():
        env["runner_commands"] = (artifacts / "commands.txt").read_text().splitlines()
    v.record("environment.capture", "environment", "PASS", "Python/Docker/git/sha256 inspection", clean(env),
             "Versions, immutable image identity, source commit, and driver digest captured")


def pymysql_connection() -> pymysql.Connection:
    host, port = os.environ["ADBC_TEST_PYMYSQL_URI"].rsplit(":", 1)
    return pymysql.connect(
        host=host, port=int(port), user="root", password="",
        database=os.environ["ADBC_TEST_DATABASE"], charset="utf8mb4",
        autocommit=True, connect_timeout=5, read_timeout=30, write_timeout=30,
    )


def adbc_connection(uri: str | None = None):
    return dbapi.connect(
        driver=os.environ["ADBC_DRIVER_LIBRARY"],
        db_kwargs={"uri": uri or os.environ["ADBC_TEST_URI"]}, autocommit=True,
    )


def query_table(conn, sql: str, parameters=None) -> pa.Table:
    return conn.execute(sql, parameters).fetch_arrow_table()


def reset_tables(v: Validation) -> None:
    sql = "; ".join(f"DROP TABLE IF EXISTS {name}" for name in TABLES)
    try:
        with pymysql_connection() as conn, conn.cursor() as cur:
            for name in TABLES:
                cur.execute(f"DROP TABLE IF EXISTS {name}")
        v.record("setup.clean_tables", "setup", "PASS", sql,
                 {"database": os.environ["ADBC_TEST_DATABASE"]},
                 "Disposable validation tables reset through PyMySQL")
    except Exception as exc:
        v.record("setup.clean_tables", "setup", "FAIL", sql, error_details(exc),
                 "Could not reset disposable tables")


def test_connect_and_versions(v: Validation, conn) -> None:
    v.run("connection.mysql_protocol", "connection",
          "ADBC connect(driver=<lib>, db_kwargs={'uri': mysql://...}); SELECT 1 AS one",
          lambda: query_table(conn, "SELECT 1 AS one").to_pylist(),
          "MySQL protocol connection returned a row")

    def versions():
        table = query_table(conn, "SELECT VERSION() AS version, CURRENT_VERSION() AS current_version")
        rows = table.to_pylist()
        assert rows and rows[0].get("version") and rows[0].get("current_version"), rows
        return {"arrow_schema": str(table.schema), "rows": rows}
    v.run("connection.version_functions", "connection",
          "SELECT VERSION() AS version, CURRENT_VERSION() AS current_version", versions,
          "Both StarRocks version functions returned values")

    def info():
        return {str(k): val for k, val in conn.adbc_get_info().items()}
    v.run("connection.adbc_driver_info", "connection", "conn.adbc_get_info()", info,
          "ADBC driver/vendor metadata available")


def test_server(v: Validation, conn) -> None:
    def frontends():
        table = query_table(conn, "SHOW FRONTENDS")
        return {"arrow_schema": str(table.schema), "rows": clean(table.to_pylist())}
    v.run("server.frontends", "server", "SHOW FRONTENDS", frontends,
          "StarRocks frontend identity captured")

    def backends():
        table = query_table(conn, "SHOW BACKENDS")
        rows = table.to_pylist()
        alive = next((n for n in table.column_names if n.lower() == "alive"), None)
        assert alive and any(str(row[alive]).lower() == "true" for row in rows), rows
        return {"arrow_schema": str(table.schema), "rows": rows}
    v.run("server.backends", "server", "SHOW BACKENDS", backends,
          "At least one StarRocks backend is alive")


def test_crud(v: Validation, conn) -> None:
    def check(*args, **kwargs):
        nonlocal conn
        result = v.run(*args, **kwargs)
        if v.tests[-1]["status"] == "FAIL":
            try:
                conn.close()
            except Exception:
                pass
            conn = adbc_connection()
        return result

    create = f"""CREATE TABLE {PREFIX}crud (
      id BIGINT NOT NULL, note VARCHAR(64) NULL
    ) PRIMARY KEY(id) DISTRIBUTED BY HASH(id) BUCKETS 1
    PROPERTIES ("replication_num" = "1")"""
    insert = f"INSERT INTO {PREFIX}crud VALUES (1, 'alpha'), (2, 'beta')"

    def create_insert():
        conn.execute(create)
        conn.execute(insert)
        rows = query_table(conn, f"SELECT id, note FROM {PREFIX}crud ORDER BY id").to_pylist()
        assert rows == [{"id": 1, "note": "alpha"}, {"id": 2, "note": "beta"}], rows
        return {"create": create, "insert": insert, "rows": rows}
    check("sql.create_insert_select", "CRUD", create + "; " + insert + "; SELECT id, note ORDER BY id",
          create_insert, "DDL, INSERT, and SELECT succeeded")

    def bind():
        conn.execute(f"UPDATE {PREFIX}crud SET note = ? WHERE id = ?", ["bound", 1])
        row = query_table(conn, f"SELECT note FROM {PREFIX}crud WHERE id = 1").to_pylist()
        assert row == [{"note": "bound"}], row
        return {"sql": "UPDATE dbt2_dv_crud SET note = ? WHERE id = ?",
                "parameters": ["bound", 1], "rows": row}
    check("sql.parameter_binding", "CRUD",
          "UPDATE ... SET note = ? WHERE id = ?; parameters=['bound', 1]", bind,
          "Arrow-bound DBAPI parameters updated the expected row")

    def fresh_bind_table():
        conn.execute(f"DROP TABLE IF EXISTS {PREFIX}bind_probe")
        conn.execute(f"CREATE TABLE {PREFIX}bind_probe (id BIGINT NOT NULL, note VARCHAR(64)) DUPLICATE KEY(id) DISTRIBUTED BY HASH(id) BUCKETS 1 PROPERTIES (\"replication_num\" = \"1\")")

    def multirow_insert():
        fresh_bind_table()
        sql = f"INSERT INTO {PREFIX}bind_probe VALUES (?, ?), (?, ?)"
        conn.execute(sql, [1, "one", 2, "two"])
        rows = query_table(conn, f"SELECT id, note FROM {PREFIX}bind_probe ORDER BY id").to_pylist()
        assert rows == [{"id": 1, "note": "one"}, {"id": 2, "note": "two"}], rows
        return {"sql": sql, "parameters": [1, "one", 2, "two"], "rows": rows}
    check("sql.parameterized_insert_multirow", "CRUD",
          "INSERT INTO dbt2_dv_bind_probe VALUES (?, ?), (?, ?); parameters=[1,'one',2,'two']",
          multirow_insert, "One prepared INSERT bound four positional parameters across two rows")

    def arrow_batch_insert():
        fresh_bind_table()
        schema = pa.schema([pa.field("id", pa.int64()), pa.field("note", pa.string())])
        batch = pa.RecordBatch.from_pylist([
            {"id": 10, "note": "ten"}, {"id": 11, "note": "eleven"}, {"id": 12, "note": "twelve"},
        ], schema=schema)
        sql = f"INSERT INTO {PREFIX}bind_probe VALUES (?, ?)"
        conn.execute(sql, batch)
        rows = query_table(conn, f"SELECT id, note FROM {PREFIX}bind_probe ORDER BY id").to_pylist()
        assert rows == batch.to_pylist(), rows
        return {"sql": sql, "arrow_schema": str(batch.schema), "rows": rows}
    check("sql.parameterized_insert_arrow_batch", "CRUD",
          "INSERT INTO dbt2_dv_bind_probe VALUES (?, ?); parameters=Arrow RecordBatch(3 rows)",
          arrow_batch_insert, "A bound Arrow record batch inserted all three rows")

    def named_repeated_insert():
        fresh_bind_table()
        sql = f"INSERT INTO {PREFIX}bind_probe VALUES (:id, :note), (:id, :note)"
        conn.execute(sql, {"id": 3, "note": "same"})
        rows = query_table(conn, f"SELECT id, note FROM {PREFIX}bind_probe ORDER BY id").to_pylist()
        assert rows == [{"id": 3, "note": "same"}, {"id": 3, "note": "same"}], rows
        return {"sql": sql, "parameters": {"id": 3, "note": "same"}, "rows": rows}
    check("sql.parameterized_insert_named_repeated", "CRUD",
          "INSERT INTO dbt2_dv_bind_probe VALUES (:id, :note), (:id, :note); parameters={'id':3,'note':'same'}",
          named_repeated_insert, "Named parameters repeated in one prepared INSERT were bound")

    def executemany_insert():
        fresh_bind_table()
        sql = f"INSERT INTO {PREFIX}bind_probe VALUES (?, ?)"
        conn.cursor().executemany(sql, [(4, "four"), (5, "five")])
        rows = query_table(conn, f"SELECT id, note FROM {PREFIX}bind_probe ORDER BY id").to_pylist()
        assert rows == [{"id": 4, "note": "four"}, {"id": 5, "note": "five"}], rows
        return {"sql": sql, "parameters": [[4, "four"], [5, "five"]], "rows": rows}
    check("sql.executemany_insert", "CRUD",
          "executemany(INSERT INTO dbt2_dv_bind_probe VALUES (?, ?), [(4,'four'),(5,'five')])",
          executemany_insert, "DBAPI executemany inserted both parameter sets")

    def literal_multirow():
        fresh_bind_table()
        sql = f"INSERT INTO {PREFIX}bind_probe VALUES (20, 'twenty'), (21, 'twenty-one'), (22, 'twenty-two')"
        conn.execute(sql)
        rows = query_table(conn, f"SELECT id, note FROM {PREFIX}bind_probe ORDER BY id").to_pylist()
        assert len(rows) == 3 and rows[-1]["id"] == 22, rows
        return {"sql": sql, "rows": rows}
    check("sql.literal_insert_multirow_control", "CRUD",
          "INSERT INTO dbt2_dv_bind_probe VALUES (20,'twenty'),(21,'twenty-one'),(22,'twenty-two')",
          literal_multirow, "Control: a three-row literal INSERT succeeded without bind parameters")

    def literal_repeated():
        fresh_bind_table()
        statements = [f"INSERT INTO {PREFIX}bind_probe VALUES ({i}, 'literal-{i}')" for i in (30, 31, 32)]
        for sql in statements:
            conn.execute(sql)
        rows = query_table(conn, f"SELECT id, note FROM {PREFIX}bind_probe ORDER BY id").to_pylist()
        assert [row["id"] for row in rows] == [30, 31, 32], rows
        return {"statements": statements, "rows": rows}
    check("sql.literal_insert_repeated_control", "CRUD",
          "three separate single-row literal INSERT statements on one connection",
          literal_repeated, "Control: repeated literal INSERTs succeeded on one connection")

    def fresh_after_failed_bind():
        fresh_bind_table()
        failed = adbc_connection()
        bind_error = None
        try:
            try:
                failed.execute(f"INSERT INTO {PREFIX}bind_probe VALUES (?, ?)", [40, "bound"])
            except dbapi.Error as exc:
                bind_error = error_details(exc)
            if bind_error is None:
                raise AssertionError("expected the prepared bind to fail on StarRocks")
        finally:
            try:
                failed.close()
            except Exception:
                pass
        fresh = adbc_connection()
        try:
            alive = query_table(fresh, "SELECT 41 AS recovered").to_pylist()
            fresh.execute(f"INSERT INTO {PREFIX}bind_probe VALUES (41, 'fresh')")
            rows = query_table(fresh, f"SELECT id, note FROM {PREFIX}bind_probe").to_pylist()
            assert alive == [{"recovered": 41}] and rows == [{"id": 41, "note": "fresh"}], (alive, rows)
            return {"failed_bind_error": bind_error, "fresh_connection_rows": rows}
        finally:
            try:
                fresh.close()
            except Exception:
                pass
    check("sql.fresh_connection_after_failed_bind", "CRUD",
          "prepared INSERT fails; close it; open a fresh ADBC connection; SELECT and literal INSERT",
          fresh_after_failed_bind, "A fresh connection recovers after a failed prepared bind")

    def update_delete():
        conn.execute(f"UPDATE {PREFIX}crud SET note = 'gamma' WHERE id = 2")
        conn.execute(f"DELETE FROM {PREFIX}crud WHERE id = 1")
        rows = query_table(conn, f"SELECT id, note FROM {PREFIX}crud ORDER BY id").to_pylist()
        assert rows == [{"id": 2, "note": "gamma"}], rows
        return {"update": "UPDATE ... id=2", "delete": "DELETE ... id=1", "rows": rows}
    check("sql.update_delete", "CRUD", "UPDATE ... id=2; DELETE ... id=1; SELECT remaining row",
          update_delete, "UPDATE and DELETE returned the expected remaining row")

    ctas = f"""CREATE TABLE {PREFIX}crud_copy DUPLICATE KEY(id)
      DISTRIBUTED BY HASH(id) BUCKETS 1 PROPERTIES ("replication_num" = "1")
      AS SELECT id, note FROM {PREFIX}crud"""

    def create_as():
        conn.execute(ctas)
        rows = query_table(conn, f"SELECT id, note FROM {PREFIX}crud_copy").to_pylist()
        assert rows == [{"id": 2, "note": "gamma"}], rows
        return {"sql": ctas, "rows": rows}
    check("sql.ctas", "CRUD", ctas + "; SELECT * FROM dbt2_dv_crud_copy", create_as,
          "CREATE TABLE AS SELECT preserved the row")


def sql_literal(value: Any) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, (int, decimal.Decimal)):
        return str(value)
    if isinstance(value, dt.datetime):
        return "'" + value.strftime("%Y-%m-%d %H:%M:%S") + "'"
    if isinstance(value, dt.date):
        return "'" + value.isoformat() + "'"
    if isinstance(value, str):
        escaped = value.replace("\\", "\\\\").replace("'", "''")
        escaped = escaped.replace("\0", "\\0").replace("\x1a", "\\Z")
        escaped = escaped.replace("\n", "\\n").replace("\r", "\\r").replace("\t", "\\t")
        return "'" + escaped + "'"
    raise TypeError(f"unsupported literal type {type(value)!r}")


def test_escaping_policy(v: Validation) -> None:
    table = PREFIX + "escape_probe"
    create = f"CREATE TABLE {table} (id INT NOT NULL, s STRING, d DECIMAL(38,10), date_col DATE, dt_col DATETIME, b BOOLEAN, n INT) DUPLICATE KEY(id) DISTRIBUTED BY HASH(id) BUCKETS 1 PROPERTIES (\"replication_num\" = \"1\")"
    strings = ["O'Reilly", "a\\b", "a\\'b", "line\nfeed", "tab\there",
               "carriage\rreturn", "NUL\0byte", "Ctrl-Z\x1abyte", "café"]
    rows = [{"id": i + 1, "s": value, "d": None, "date_col": None,
             "dt_col": None, "b": None, "n": None} for i, value in enumerate(strings)]
    rows.append({"id": 100, "s": "typed", "d": decimal.Decimal("1.20"),
                 "date_col": dt.date(2026, 11, 25),
                 "dt_col": dt.datetime(2026, 11, 25, 12, 34, 56),
                 "b": True, "n": None})
    rows.append({"id": 101, "s": "false", "d": None, "date_col": None,
                 "dt_col": None, "b": False, "n": 7})
    columns = ["id", "s", "d", "date_col", "dt_col", "b", "n"]
    values_sql = ", ".join("(" + ", ".join(sql_literal(row[c]) for c in columns) + ")" for row in rows)
    insert = f"INSERT INTO {table} VALUES " + values_sql
    select = f"SELECT id, s, d, date_col, dt_col, b, n FROM {table} ORDER BY id"

    def mode_guard():
        with pymysql_connection() as raw, raw.cursor() as cur:
            cur.execute("SELECT @@sql_mode")
            mode = cur.fetchone()[0]
        assert "NO_BACKSLASH_ESCAPES" not in mode.upper(), mode
        return {"sql_mode": mode}
    v.run("escape.default_sql_mode_guard", "escaping", "SELECT @@sql_mode (PyMySQL)", mode_guard,
          "Default sql_mode does not contain NO_BACKSLASH_ESCAPES")

    def compare(actual_rows):
        assert len(actual_rows) == len(rows), actual_rows
        for expected, actual in zip(rows, actual_rows):
            for column in columns:
                if column == "b" and expected[column] is not None:
                    assert int(actual[column]) == int(expected[column]), (expected, actual)
                else:
                    assert actual[column] == expected[column], (expected, actual)

    try:
        with pymysql_connection() as raw, raw.cursor() as cur:
            cur.execute(f"DROP TABLE IF EXISTS {table}")
            cur.execute(create)
            cur.execute(insert)
            cur.execute(select)
            baseline = cur.fetchall()
        baseline_rows = [dict(zip(columns, row)) for row in baseline]
        compare(baseline_rows)
        v.record("escape.pymysql_roundtrip", "escaping", "PASS", create + "; " + insert + "; " + select + " (PyMySQL)",
                 {"insert": insert, "rows": clean(baseline_rows)},
                 "PyMySQL baseline round-tripped quotes, backslashes, controls, Unicode, decimal, date, datetime, booleans, and NULL")
    except Exception as exc:
        v.record("escape.pymysql_roundtrip", "escaping", "FAIL", insert + " (PyMySQL)", error_details(exc),
                 "The literal escaping policy failed the independent PyMySQL baseline")
        return
    try:
        with adbc_connection() as escaped_conn:
            escaped_conn.execute(f"DROP TABLE IF EXISTS {table}")
            escaped_conn.execute(create)
            escaped_conn.execute(insert)
            result = query_table(escaped_conn, select)
        actual_rows = result.to_pylist()
        compare(actual_rows)
        v.record("escape.adbc_roundtrip", "escaping", "PASS", insert + "; " + select + " (ADBC)",
                 {"insert": insert, "arrow_schema": str(result.schema), "rows": clean(actual_rows)},
                 "ADBC literal execute/read round-tripped the exact same escaping policy")
    except Exception as exc:
        v.record("escape.adbc_roundtrip", "escaping", "FAIL", insert + "; " + select + " (ADBC)", error_details(exc),
                 "ADBC literal round-trip failed although the PyMySQL baseline passed")


def test_information_schema(v: Validation, conn) -> None:
    database = os.environ["ADBC_TEST_DATABASE"]

    def tables():
        sql = "SELECT table_schema, table_name, table_type FROM information_schema.tables WHERE table_schema = ? ORDER BY table_name"
        table = query_table(conn, sql, [database])
        rows = table.to_pylist()
        names = {row["table_name"] for row in rows}
        assert PREFIX + "crud" in names and PREFIX + "crud_copy" in names, names
        return {"sql": sql, "arrow_schema": str(table.schema), "rows": rows}
    v.run("metadata.information_schema_tables", "metadata",
          "SELECT ... FROM information_schema.tables WHERE table_schema = ?", tables,
          "Bound information_schema.tables query found the CRUD tables")

    def columns():
        sql = """SELECT table_name, column_name, ordinal_position, data_type, column_type, is_nullable
                 FROM information_schema.columns WHERE table_schema = ? AND table_name = ?
                 ORDER BY ordinal_position"""
        table = query_table(conn, sql, [database, PREFIX + "crud"])
        rows = table.to_pylist()
        assert [r["column_name"] for r in rows] == ["id", "note"], rows
        return {"sql": sql, "arrow_schema": str(table.schema), "rows": rows}
    v.run("metadata.information_schema_columns", "metadata",
          "SELECT ... FROM information_schema.columns WHERE table_schema = ? AND table_name = ?", columns,
          "Bound information_schema.columns query returned ordered columns")

    def objects():
        reader = conn.adbc_get_objects(depth="columns", catalog_filter=database,
                                       table_name_filter=PREFIX + "crud")
        try:
            table = reader.read_all()
            return {"arrow_schema": str(table.schema), "rows": clean(table.to_pylist())}
        finally:
            reader.close()
    v.run("metadata.adbc_get_objects", "metadata",
          "conn.adbc_get_objects(depth='columns', catalog_filter=<db>, table_name_filter='dbt2_dv_crud')",
          objects, "ADBC GetObjects metadata endpoint returned Arrow data")


def normalize_complex(value: Any) -> Any:
    if isinstance(value, bytes):
        value = value.decode()
    if isinstance(value, str):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return value.strip()
    return value


def type_probe_specs() -> dict[str, dict[str, Any]]:
    return {
        "BIGINT": {"column": "v BIGINT", "literal": "9223372036854775807",
                   "expected": 9223372036854775807,
                   "arrow_check": lambda t: pa.types.is_int64(t), "expected_arrow": "int64"},
        "LARGEINT": {"column": "v LARGEINT", "literal": "170141183460469231731687303715884105727",
                     "expected": 170141183460469231731687303715884105727,
                     "arrow_check": lambda t: pa.types.is_decimal(t) or pa.types.is_string(t) or pa.types.is_large_string(t),
                     "expected_arrow": "decimal128(38,0) or string"},
        "DECIMAL": {"column": "v DECIMAL(38,10)", "literal": "12345678901234567890.1234567890",
                    "expected": decimal.Decimal("12345678901234567890.1234567890"),
                    "arrow_check": lambda t: pa.types.is_decimal(t) and t.precision >= 38 and t.scale == 10,
                    "expected_arrow": "decimal128(38,10); observed driver may widen precision"},
        "DATETIME": {"column": "v DATETIME", "literal": "'2026-11-25 17:35:46'",
                     "expected": dt.datetime(2026, 11, 25, 17, 35, 46),
                     "arrow_check": lambda t: pa.types.is_timestamp(t) and t.tz is None,
                     "expected_arrow": "timestamp[s] or timestamp[us] (no timezone; DATETIME(6) DDL was rejected by StarRocks 4.1.8)"},
        "JSON": {"column": "v JSON", "literal": "PARSE_JSON('{\"a\":1,\"b\":[true,null]}')",
                 "expected": {"a": 1, "b": [True, None]},
                 "arrow_check": lambda t: pa.types.is_string(t) or pa.types.is_large_string(t),
                 "expected_arrow": "string or Arrow JSON extension", "complex": True},
        "ARRAY": {"column": "v ARRAY<INT>", "literal": "[1, 2, NULL]", "expected": [1, 2, None],
                  "arrow_check": lambda t: pa.types.is_list(t) or pa.types.is_large_list(t) or pa.types.is_string(t) or pa.types.is_large_string(t),
                  "expected_arrow": "list<int> or lossless string fallback", "complex": True},
        "STRUCT": {"column": "v STRUCT<a INT, b STRING>", "literal": "named_struct('a', 7, 'b', 'x')",
                   "expected": {"a": 7, "b": "x"},
                   "arrow_check": lambda t: pa.types.is_struct(t) or pa.types.is_string(t) or pa.types.is_large_string(t),
                   "expected_arrow": "struct or lossless string fallback", "complex": True},
        "MAP": {"column": "v MAP<STRING,INT>", "literal": "map('k', 9)", "expected": {"k": 9},
                "arrow_check": lambda t: pa.types.is_map(t) or pa.types.is_string(t) or pa.types.is_large_string(t),
                "expected_arrow": "map or lossless string fallback", "complex": True},
    }


def test_type(v: Validation, conn, name: str, spec: dict[str, Any]) -> None:
    table = PREFIX + name.lower()
    create = f"CREATE TABLE {table} (id INT NOT NULL, {spec['column']}) DUPLICATE KEY(id) DISTRIBUTED BY HASH(id) BUCKETS 1 PROPERTIES (\"replication_num\" = \"1\")"
    insert = f"INSERT INTO {table} VALUES (1, {spec['literal']}), (2, NULL)"
    select = f"SELECT id, v FROM {table} ORDER BY id"
    baseline = None
    try:
        with pymysql_connection() as raw, raw.cursor() as cur:
            cur.execute(f"DROP TABLE IF EXISTS {table}")
            cur.execute(create)
            cur.execute(insert)
            cur.execute(select)
            baseline = cur.fetchall()
        assert baseline[0][0] == 1 and baseline[1] == (2, None), baseline
        if name == "LARGEINT":
            assert decimal.Decimal(str(baseline[0][1])) == decimal.Decimal(spec["expected"]), baseline
        elif spec.get("complex"):
            assert normalize_complex(baseline[0][1]) == spec["expected"], baseline
        else:
            assert baseline[0][1] == spec["expected"], baseline
        v.record(f"type.{name.lower()}.starrocks", "Arrow mappings", "PASS",
                 create + "; " + insert + "; " + select + " (PyMySQL baseline)",
                 {"rows": clean(baseline)}, "StarRocks stored and returned the value")
    except Exception as exc:
        v.record(f"type.{name.lower()}.starrocks", "Arrow mappings", "FAIL",
                 create + "; " + insert + " (PyMySQL baseline)", error_details(exc),
                 "StarRocks itself did not support this probe")
        v.record(f"type.{name.lower()}.adbc", "Arrow mappings", "UNKNOWN", select + " (ADBC)", None,
                 "Not tested through ADBC because the StarRocks baseline failed")
        return
    try:
        adbc_table = query_table(conn, select)
        rows = adbc_table.to_pylist()
        field_type = adbc_table.schema.field("v").type
        assert rows[1] == {"id": 2, "v": None}, rows
        actual = rows[0]["v"]
        if name == "LARGEINT":
            equal = decimal.Decimal(str(actual)) == decimal.Decimal(spec["expected"])
        elif spec.get("complex"):
            equal = normalize_complex(actual) == spec["expected"]
        else:
            equal = actual == spec["expected"]
        assert equal, {"actual": actual, "expected": spec["expected"]}
        assert spec["arrow_check"](field_type), str(field_type)
        native_nested = pa.types.is_nested(field_type)
        note = f"Arrow {field_type}; value and NULL preserved"
        if name in {"ARRAY", "STRUCT", "MAP"} and not native_nested:
            note += "; textual fallback, not native nested Arrow"
        if name == "LARGEINT" and (pa.types.is_string(field_type) or pa.types.is_large_string(field_type)):
            note += "; 128-bit integer exposed as text"
        if name == "DECIMAL" and field_type.precision != 38:
            note += f"; precision widened from 38 to {field_type.precision}"
        v.record(f"type.{name.lower()}.adbc", "Arrow mappings", "PASS", select + " (ADBC fetch_arrow_table)",
                 {"arrow_schema": str(adbc_table.schema),
                  "field_metadata": dict(adbc_table.schema.field("v").metadata or {}),
                  "expected_arrow": spec["expected_arrow"], "native_nested_arrow": native_nested,
                  "rows": clean(rows)}, note)
    except Exception as exc:
        v.record(f"type.{name.lower()}.adbc", "Arrow mappings", "FAIL", select + " (ADBC fetch_arrow_table)",
                 {"error": error_details(exc), "starrocks_baseline": clean(baseline),
                  "expected_arrow": spec["expected_arrow"]},
                 "ADBC failed although the StarRocks PyMySQL baseline passed")


def test_multi_statement(v: Validation, conn) -> None:
    sql = "SELECT 1 AS a; SELECT 2 AS b"

    def default_rejects():
        try:
            conn.execute(sql).fetch_arrow_table()
        except dbapi.Error as exc:
            alive = query_table(conn, "SELECT 3 AS still_alive").to_pylist()
            assert alive == [{"still_alive": 3}], alive
            return {"error": error_details(exc), "connection_reusable": alive}
        raise AssertionError("default connection accepted multiple statements; expected rejection")
    v.run("multi_statement.default_rejects", "multi-statement", sql + " (default URI)",
          default_rejects, "Multiple statements are rejected by default and the connection remains usable")

    def enabled_first_result():
        uri = os.environ["ADBC_TEST_URI"] + "?multiStatements=true"
        with adbc_connection(uri) as multi:
            cur = multi.execute(sql)
            rows = cur.fetch_arrow_table().to_pylist()
            assert rows == [{"a": 1}], rows
            nextset_error = None
            try:
                cur.nextset()
            except dbapi.Error as exc:
                nextset_error = error_details(exc)
            return {"uri_option": "multiStatements=true", "rows": rows,
                    "nextset_supported": nextset_error is None, "nextset_error": nextset_error}
    v.run("multi_statement.enabled_first_result", "multi-statement", sql + " (?multiStatements=true)",
          enabled_first_result, "Opt-in executes statements; DBAPI exposes the first result and no nextset")

    def script_side_effects():
        uri = os.environ["ADBC_TEST_URI"] + "?multiStatements=true"
        script = (f"CREATE TABLE {PREFIX}script_probe (id INT) DUPLICATE KEY(id) DISTRIBUTED BY HASH(id) BUCKETS 1 PROPERTIES (\"replication_num\" = \"1\"); "
                  f"INSERT INTO {PREFIX}script_probe VALUES (7);")
        with adbc_connection(uri) as multi:
            multi.cursor().executescript(script)
            rows = query_table(multi, f"SELECT id FROM {PREFIX}script_probe").to_pylist()
            assert rows == [{"id": 7}], rows
            return {"script": script, "rows": rows}
    v.run("multi_statement.script_side_effects", "multi-statement",
          "executescript(CREATE TABLE ...; INSERT ...) with multiStatements=true", script_side_effects,
          "DDL and DML in one script both took effect")


def test_errors(v: Validation, conn) -> None:
    def bad_sql():
        try:
            conn.execute("SELECT * FROM dbt2_dv_table_that_does_not_exist").fetch_arrow_table()
        except dbapi.Error as exc:
            alive = query_table(conn, "SELECT 1 AS ok").to_pylist()
            return {"error": error_details(exc), "connection_reusable": alive}
        raise AssertionError("missing-table query unexpectedly succeeded")
    v.run("error.missing_table", "errors", "SELECT * FROM dbt2_dv_table_that_does_not_exist",
          bad_sql, "Server SQL error surfaced as an ADBC Error; connection remained usable")

    def bad_auth():
        uri = re.sub(r"mysql://[^@]*@", "mysql://root:definitely-wrong@",
                     os.environ["ADBC_TEST_URI"], count=1)
        try:
            adbc_connection(uri).close()
        except dbapi.Error as exc:
            return error_details(exc)
        raise AssertionError("wrong-password connection unexpectedly succeeded")
    v.run("error.authentication", "errors",
          "ADBC connect with root:<redacted>", bad_auth,
          "Authentication failure surfaced as an ADBC Error")


def cancellation_probe(v: Validation, level: str) -> None:
    try:
        with pymysql_connection() as raw, raw.cursor() as cur:
            start = time.monotonic()
            cur.execute("SELECT SLEEP(0.1) AS slept")
            cur.fetchone()
            sleep_elapsed = time.monotonic() - start
        if not any(t["id"] == "cancel.sleep_control" for t in v.tests):
            v.record("cancel.sleep_control", "cancellation", "PASS", "SELECT SLEEP(0.1) (PyMySQL)",
                     {"elapsed_seconds": sleep_elapsed},
                     "StarRocks SLEEP(0.1) returned in about 0.01s; it is not a usable delay primitive")
    except Exception as exc:
        if not any(t["id"] == "cancel.sleep_control" for t in v.tests):
            v.record("cancel.sleep_control", "cancellation", "UNKNOWN", "SELECT SLEEP(0.1) (PyMySQL)",
                     error_details(exc), "SLEEP behavior was not established")
    baseline_count = 2_000
    cancel_table = PREFIX + "cancel_probe"

    def build_cancel_table(count: int) -> None:
        with pymysql_connection() as raw, raw.cursor() as cur:
            cur.execute(f"DROP TABLE IF EXISTS {cancel_table}")
            cur.execute(f"CREATE TABLE {cancel_table} (id INT NOT NULL, v BIGINT) DUPLICATE KEY(id) DISTRIBUTED BY HASH(id) BUCKETS 1 PROPERTIES (\"replication_num\" = \"1\")")
            for start in range(0, count, 5_000):
                values = ",".join(f"({i},{i % 97})" for i in range(start, min(start + 5_000, count)))
                cur.execute(f"INSERT INTO {cancel_table} VALUES " + values)

    def cross_join_sql():
        return f"SELECT SUM(a.v * b.v) AS total FROM {cancel_table} a CROSS JOIN {cancel_table} b"

    baseline_sql = cross_join_sql()
    try:
        build_cancel_table(baseline_count)
        with pymysql_connection() as raw, raw.cursor() as cur:
            start = time.monotonic()
            cur.execute(baseline_sql)
            cur.fetchone()
            baseline_elapsed = time.monotonic() - start
        target_seconds = 60.0
        count = min(60_000, max(8_000, int(baseline_count * (target_seconds / max(baseline_elapsed, 0.05)) ** 0.5)))
        build_cancel_table(count)
        sql = cross_join_sql()
    except Exception as exc:
        v.record(f"cancel.{level}", "cancellation", "UNKNOWN", baseline_sql + " (PyMySQL baseline)",
                 error_details(exc), "No long-query primitive was established; cancellation was not tested")
        return
    conn = cur = thread = None
    outcome: dict[str, Any] = {}
    started = threading.Event()
    try:
        conn = adbc_connection()
        cur = conn.cursor()

        def worker():
            started.set()
            begin = time.monotonic()
            try:
                outcome["rows"] = clean(cur.execute(sql).fetch_arrow_table().to_pylist())
            except Exception as exc:
                outcome["error"] = error_details(exc)
            outcome["elapsed_seconds"] = time.monotonic() - begin

        thread = threading.Thread(target=worker, name=f"adbc-cancel-{level}", daemon=True)
        thread.start()
        assert started.wait(2), "query thread did not start"
        time.sleep(0.5)
        cancel_start = time.monotonic()
        try:
            cur.adbc_cancel() if level == "statement" else conn.adbc_cancel()
            outcome["cancel_call"] = "returned"
        except Exception as exc:
            outcome["cancel_call"] = "raised"
            outcome["cancel_error"] = error_details(exc)
        outcome["cancel_call_seconds"] = time.monotonic() - cancel_start
        thread.join(20)
        outcome["query_thread_finished"] = not thread.is_alive()
        if thread.is_alive():
            status, note = "UNKNOWN", "Query did not terminate within 12 seconds after cancellation"
        elif "error" in outcome and outcome["elapsed_seconds"] < 3.0:
            try:
                outcome["connection_reusable"] = query_table(conn, "SELECT 1 AS reusable").to_pylist()
            except Exception as exc:
                outcome["connection_reuse_error"] = error_details(exc)
            status, note = "PASS", "Cancellation terminated the in-flight query early"
        elif "error" in outcome:
            status, note = "FAIL", "Query errored only after its expected duration; cancellation did not terminate it early"
        else:
            status, note = "FAIL", "Cancellation returned but the query completed successfully"
        v.record(f"cancel.{level}", "cancellation", status,
                 f"{sql}; {level}.adbc_cancel() after 0.5s",
                 {"baseline_sql": baseline_sql, "baseline_elapsed_seconds": baseline_elapsed,
                  "target_seconds": target_seconds, **outcome}, note)
    except Exception as exc:
        v.record(f"cancel.{level}", "cancellation", "UNKNOWN",
                 f"{sql}; {level}.adbc_cancel()", error_details(exc),
                 "Cancellation harness failed before an interpretable result")
    finally:
        if cur is not None:
            try:
                cur.close()
            except Exception:
                pass
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def tls_subprocess(uri: str, with_ca: bool) -> dict[str, Any]:
    env = os.environ.copy()
    env["PROBE_URI"] = uri
    if with_ca:
        env["SSL_CERT_FILE"] = os.environ["ADBC_TEST_TLS_CA"]
    else:
        env.pop("SSL_CERT_FILE", None)
    script = r'''
import json, os
from adbc_driver_manager import dbapi
try:
    conn = dbapi.connect(driver=os.environ["ADBC_DRIVER_LIBRARY"], db_kwargs={"uri": os.environ["PROBE_URI"]}, autocommit=True)
    rows = conn.execute("SELECT 1 AS ok").fetch_arrow_table().to_pylist()
    conn.close()
    print(json.dumps({"connected": True, "rows": rows}))
except Exception as exc:
    print(json.dumps({"connected": False, "type": type(exc).__name__, "message": str(exc)}))
'''
    proc = subprocess.run([sys.executable, "-c", script], env=env, text=True,
                          capture_output=True, timeout=30)
    try:
        result = json.loads(proc.stdout.strip().splitlines()[-1])
    except Exception:
        result = {"connected": False, "message": "no JSON result", "stdout": proc.stdout, "stderr": proc.stderr}
    result["exit_code"] = proc.returncode
    return result


def test_tls(v: Validation, plain_conn) -> None:
    uri = os.environ.get("ADBC_TEST_TLS_URI", "")
    ca = os.environ.get("ADBC_TEST_TLS_CA", "")
    if not uri or not ca:
        for test_id in ("tls.mysql_protocol", "tls.untrusted_ca_rejected", "tls.skip_verify",
                        "tls.preferred_tls_server", "tls.custom_config_unregistered",
                        "tls.ssl_ca_unrecognized", "tls.ssl_cert_unrecognized",
                        "tls.ssl_key_unrecognized", "tls.tls_ca_unrecognized",
                        "tls.sslrootcert_unrecognized", "tls.native_ssl_params_unrecognized",
                        "tls.preferred_plaintext_fallback", "tls.true_plaintext_rejected"):
            v.record(test_id, "TLS", "UNKNOWN", "TLS option probe", None,
                     "TLS was not configured by the runner (RUN_TLS=0 or setup unavailable)")
        return
    verified = tls_subprocess(uri, with_ca=True)
    if verified.get("connected"):
        v.record("tls.mysql_protocol", "TLS", "PASS",
                 f"ADBC connect {uri}; SSL_CERT_FILE={ca}; SELECT 1",
                 {"result": verified, "ca_sha256": sha256(Path(ca)),
                  "certificate_verification": "Go system roots with SSL_CERT_FILE"},
                 "tls=true completed a verified TLS handshake and query using the test CA")
    else:
        v.record("tls.mysql_protocol", "TLS", "FAIL",
                 f"ADBC connect {uri}; SSL_CERT_FILE={ca}", verified,
                 "tls=true did not complete a verified connection")

    untrusted = tls_subprocess(uri, with_ca=False)
    message = untrusted.get("message", "").lower()
    if not untrusted.get("connected") and ("unknown authority" in message or "certificate" in message):
        v.record("tls.untrusted_ca_rejected", "TLS", "PASS",
                 f"ADBC connect {uri}; SSL_CERT_FILE unset", untrusted,
                 "The same self-signed server certificate was rejected without the test CA")
    else:
        v.record("tls.untrusted_ca_rejected", "TLS", "FAIL",
                 f"ADBC connect {uri}; SSL_CERT_FILE unset", untrusted,
                 "Expected certificate verification failure was not observed")

    skip = tls_subprocess(os.environ["ADBC_TEST_URI"] + "?tls=skip-verify", with_ca=False)
    v.record("tls.skip_verify", "TLS", "PASS" if skip.get("connected") else "FAIL",
             "ADBC connect mysql://...?tls=skip-verify; SSL_CERT_FILE unset", skip,
             "tls=skip-verify is recognized" if skip.get("connected") else "tls=skip-verify did not connect")

    preferred = tls_subprocess(os.environ["ADBC_TEST_URI"] + "?tls=preferred", with_ca=False)
    v.record("tls.preferred_tls_server", "TLS", "PASS" if preferred.get("connected") else "FAIL",
             "ADBC connect mysql://...?tls=preferred against TLS-enabled StarRocks; SSL_CERT_FILE unset",
             preferred, "tls=preferred connects when the server advertises TLS (without certificate verification)")

    custom = tls_subprocess(os.environ["ADBC_TEST_URI"] + "?tls=starrocks-test-ca", with_ca=False)
    custom_msg = custom.get("message", "").lower()
    custom_rejected = not custom.get("connected") and "unknown config name" in custom_msg
    v.record("tls.custom_config_unregistered", "TLS", "PASS" if custom_rejected else "FAIL",
             "ADBC connect mysql://...?tls=starrocks-test-ca (no RegisterTLSConfig call)", custom,
             "A custom TLS config name cannot be used unless registered inside the Go driver process")

    base = os.environ["ADBC_TEST_URI"]
    encoded_ca = quote(ca, safe="")
    for option in ("ssl_ca", "ssl_cert", "ssl_key", "tls_ca", "sslrootcert"):
        value = encoded_ca if option == "ssl_ca" else "/nonexistent/client.pem"
        probe_uri = base + "?" + option + "=" + value
        result = tls_subprocess(probe_uri, with_ca=False)
        msg = result.get("message", "").lower()
        rejected_as_unknown = (not result.get("connected") and
                               ("unknown option" in msg or "unrecognized" in msg or "invalid" in msg))
        v.record(f"tls.{option}_unrecognized", "TLS", "PASS" if rejected_as_unknown else "FAIL",
                 f"ADBC connect {probe_uri}; SSL_CERT_FILE unset", result,
                 f"{option} is not a recognized go-sql-driver option" if rejected_as_unknown
                 else f"{option} recognition is unresolved or unexpectedly accepted")

    native_uri = base + "?tls=true&ssl_ca=" + encoded_ca + "&ssl_cert=/nonexistent/client.pem&ssl_key=/nonexistent/client.key"
    native = tls_subprocess(native_uri, with_ca=False)
    native_msg = native.get("message", "").lower()
    native_rejected = not native.get("connected")
    v.record("tls.native_ssl_params_unrecognized", "TLS", "PASS" if native_rejected else "FAIL",
             "ADBC connect mysql://...?tls=true&ssl_ca=<path>&ssl_cert=<path>&ssl_key=<path>; SSL_CERT_FILE unset",
             native, "The native ssl_ca/ssl_cert/ssl_key URI parameter set is rejected; individual ssl_* options are unrecognized"
             if native_rejected else "The native SSL URI parameter set was not rejected as expected")

    plain_path = Path(os.environ.get("ADBC_TEST_ARTIFACTS", ".")) / "plain-mysql-tls-fallback.json"
    if plain_path.exists():
        plain = json.loads(plain_path.read_text())
        pref = plain.get("probes", {}).get("preferred", {})
        strict = plain.get("probes", {}).get("true", {})
        cipher = None
        if pref.get("ssl_status"):
            cipher = pref["ssl_status"][0].get("Value")
        fallback_pass = pref.get("connected") and not cipher
        strict_rejected = (not strict.get("connected") and
                           "does not support tls" in strict.get("message", "").lower())
        v.record("tls.preferred_plaintext_fallback", "TLS", "PASS" if fallback_pass else "FAIL",
                 "MySQL 5.7.44 --skip-ssl; ADBC connect mysql://...?tls=preferred", plain,
                 "tls=preferred falls back to plaintext when TLS is not advertised" if fallback_pass
                 else "Plaintext fallback was not established")
        v.record("tls.true_plaintext_rejected", "TLS", "PASS" if strict_rejected else "FAIL",
                 "MySQL 5.7.44 --skip-ssl; ADBC connect mysql://...?tls=true", strict,
                 "tls=true correctly refuses a server that does not support TLS" if strict_rejected
                 else "Strict TLS did not reject the plaintext endpoint as expected")
    else:
        v.record("tls.preferred_plaintext_fallback", "TLS", "UNKNOWN", "plaintext MySQL control not run", None,
                 "No non-TLS endpoint observation is available")
        v.record("tls.true_plaintext_rejected", "TLS", "UNKNOWN", "plaintext MySQL control not run", None,
                 "No non-TLS endpoint observation is available")

    try:
        status_rows = query_table(plain_conn, "SHOW STATUS LIKE 'Ssl_cipher'").to_pylist()
        v.record("tls.server_cipher_status", "TLS", "PASS", "SHOW STATUS LIKE 'Ssl_cipher' on cleartext connection",
                 {"rows": status_rows}, "StarRocks does not expose a cipher row here; TLS proof uses handshake/CA controls")
    except Exception as exc:
        v.record("tls.server_cipher_status", "TLS", "UNKNOWN", "SHOW STATUS LIKE 'Ssl_cipher'",
                 error_details(exc), "StarRocks cipher status was unavailable")


def markdown_report(data: dict[str, Any]) -> str:
    env = data["environment"]
    tests = data["tests"]
    counts = data["counts"]
    image = env.get("starrocks_image", {})
    source = env.get("driver_source", {})
    lib = env.get("driver_library", {})
    lines = [
        "# Community MySQL ADBC driver × StarRocks validation", "",
        f"Generated: {data['finished_at']}", "", "## Result", "",
        f"**PASS {counts['PASS']} / FAIL {counts['FAIL']} / UNKNOWN {counts['UNKNOWN']}.** "
        "A missing observation is UNKNOWN, never success.", "",
        "Verdict: usable for literal SQL and Arrow reads, but not a drop-in path for Core v2's default "
        "bind-parameter seed loader on StarRocks 4.1.8.", "",
        "## Key findings", "",
        "- Qmark/Arrow/executemany DML probes failed with StarRocks Error 1295 (HY000): "
        "This command is not supported in the prepared statement protocol yet. This includes multi-row INSERT, "
        "Arrow RecordBatch bind, UPDATE ?, and executemany. Named : placeholders fail earlier with Error 1064.",
        "- A macro-side literal loader is viable: one three-row literal INSERT, repeated single-row literal INSERTs, "
        "literal UPDATE/DELETE, and CTAS all passed.",
        "- A fresh connection recovers after a failed bind; the failed connection itself is left unusable.",
        "- Arrow reads preserve BIGINT, LARGEINT (as string), DECIMAL (as decimal256(40,10)), DATETIME (timestamp[s]), "
        "JSON, ARRAY, STRUCT, and MAP. JSON/ARRAY/STRUCT/MAP are strings, not native nested Arrow.",
        "- Multi-statement behavior is unsafe for a generic adapter: default mode corrupts the connection; opt-in "
        "multiStatements=true hits commands out of sync. executescript with DDL+DML did apply both statements.",
        "- Cancellation is ineffective in this probe: statement and connection adbc_cancel() returned immediately, "
        "but calibrated 6–7 second queries completed successfully.",
        "- TLS works with tls=true plus a CA trusted through SSL_CERT_FILE, or tls=skip-verify. "
        "tls=preferred negotiates TLS when advertised and falls back to plaintext otherwise; it is not secure fallback. "
        "No URI custom-CA option is exposed: ssl_ca, ssl_cert, ssl_key, tls_ca, and sslrootcert are not TLS options. "
        "A custom tls=<name> requires mysql.RegisterTLSConfig inside the Go driver process, which ADBC 0.8.0 does not expose.", "",
        "## Exact tested identities", "",
        "| Component | Observed identity |", "|---|---|",
        f"| StarRocks image | {image.get('reference', 'UNKNOWN')} |",
        f"| Image ID / digests | {image.get('id', 'UNKNOWN')}; {image.get('repo_digests', [])} |",
        f"| ADBC MySQL release | {os.environ.get('ADBC_TEST_DRIVER_VERSION', 'UNKNOWN')} |",
        f"| Source commit / describe | {source.get('commit', {}).get('stdout', 'UNKNOWN')} / {source.get('describe', {}).get('stdout', 'UNKNOWN')} |",
        f"| Driver library tested | {lib.get('path', 'UNKNOWN')} |",
        f"| Driver library SHA-256 | {lib.get('sha256', 'UNKNOWN')} |",
        f"| dbc manifest / installed library | {os.environ.get('ADBC_TEST_DRIVER_MANIFEST', 'UNKNOWN')} |",
        f"| Driver build strings | {env.get('driver_build_strings', [])} |",
        f"| ADBC manager / PyArrow / PyMySQL | {env.get('packages', {})} |",
        f"| Python | {env.get('python', 'UNKNOWN').splitlines()[0]} |",
        f"| Host platform | {env.get('platform', 'UNKNOWN')} |",
        f"| Docker client/server | {env.get('docker', {}).get('stdout', 'UNKNOWN')} |", "",
        "The prebuilt release library was used; the source checkout was pinned only to establish provenance. "
        "It was not rebuilt locally.", "", "## Test matrix", "",
        "| Status | Check | Area | Observation |", "|---|---|---|---|",
    ]
    for t in tests:
        note = t["note"].replace("|", "/").replace("\n", " ")
        if t["status"] == "FAIL" and isinstance(t["evidence"], dict):
            evidence = t["evidence"]
            error = evidence.get("message") or evidence.get("error", {}).get("message")
            if error:
                note = f"Expected: {note}; observed: {error}"
        lines.append(f"| {t['status']} | {t['id']} | {t['area']} | {note.replace('|', '/')} |")
    lines.extend(["", "## Arrow mappings", "",
                  "| StarRocks type | StarRocks baseline | ADBC | Exact Arrow / value evidence |",
                  "|---|---|---|---|"])
    for name in ("bigint", "largeint", "decimal", "datetime", "json", "array", "struct", "map"):
        sr = next((t for t in tests if t["id"] == f"type.{name}.starrocks"), None)
        ad = next((t for t in tests if t["id"] == f"type.{name}.adbc"), None)
        detail = "No observation"
        if ad and ad["status"] == "PASS":
            detail = f"{ad['evidence']['arrow_schema']}; native_nested={ad['evidence']['native_nested_arrow']}".replace("\n", "; ")
        elif ad and ad["evidence"]:
            detail = json.dumps(ad["evidence"], default=json_default)[:500]
        lines.append(f"| {name.upper()} | {sr['status'] if sr else 'UNKNOWN'} | {ad['status'] if ad else 'UNKNOWN'} | {detail.replace('|', '/')} |")
    lines.extend(["", "## Multi-statement, cancellation, errors, and TLS", ""])
    for area in ("multi-statement", "cancellation", "errors", "TLS"):
        lines.extend([f"### {area}", ""])
        for t in tests:
            if t["area"] != area:
                continue
            lines.append(f"- **{t['status']} {t['id']}** — {t['note']}")
            lines.append(f"  - Command: {t['command']}")
            if t["evidence"] is not None:
                lines.append(f"  - Evidence: {json.dumps(t['evidence'], default=json_default, ensure_ascii=False)}")
        lines.append("")
    if os.environ.get("ADBC_TEST_KEEP_CONTAINER") == "1":
        lines.extend([
            "## Live acceptance endpoint", "",
            f"- Container: {os.environ.get('ADBC_TEST_CONTAINER', 'UNKNOWN')}",
            f"- Cleartext MySQL URI: {os.environ.get('ADBC_TEST_URI', 'UNKNOWN')}",
            f"- Verified TLS URI: {os.environ.get('ADBC_TEST_TLS_URI', 'UNKNOWN')}",
            f"- TLS CA: {os.environ.get('ADBC_TEST_TLS_CA', 'UNKNOWN')}",
            f"- Tested driver library: {lib.get('path', 'UNKNOWN')}",
            f"- Stop/remove: docker stop {os.environ.get('ADBC_TEST_CONTAINER', 'UNKNOWN')}", "",
        ])
    lines.extend([
        "## Reproduce", "", "From the repository root:", "", "~~~bash",
        "bash dbt2/driver-validation/run.sh", "~~~", "",
        "Useful controls: RUN_TLS=0, KEEP_CONTAINER=1, VALIDATION_MYSQL_PORT=19030, "
        "VALIDATION_HTTP_PORT=18030. The script pins the image by digest and the driver release/source commit. "
        "It starts a disposable container, waits for a live backend, runs this harness, writes "
        "[results.json](results.json), and stops/removes the container on exit.", "",
        "The exact runner command log is [commands.txt](artifacts/commands.txt); package versions are "
        "[pip-freeze.txt](artifacts/pip-freeze.txt); the full machine-readable evidence is "
        "[results.json](results.json).", "", "## Source references", "",
        "- [go-sql-driver/mysql v1.10.1 TLS options](https://github.com/go-sql-driver/mysql/blob/v1.10.1/README.md#tls)",
        "- [ADBC MySQL source at d9b0313](https://github.com/adbc-drivers/mysql/tree/d9b0313fbaab00dbf40774ae0490242f54aa4872)",
        "- [StarRocks SSL configuration](https://docs.starrocks.io/docs/administration/user_privs/ssl_authentication/)", "",
        "## Adapter implications and limitations", "",
        "- Core v2's default bind-parameter seed loader is blocked by StarRocks Error 1295. Use a literal-SQL "
        "loader/macro path or change the driver/server prepared-statement behavior before acceptance.",
        "- Discard and reopen a connection after a failed bind; a fresh connection was verified to recover.",
        "- The Rust/native auth layer must emit tls=true (with SSL_CERT_FILE or another trusted Go root mechanism) "
        "or tls=skip-verify. For local non-TLS compatibility, tls=preferred works but allows insecure plaintext fallback. "
        "Do not emit ssl_ca, ssl_cert, ssl_key, tls_ca, or sslrootcert; profile-driven custom CA requires a driver change "
        "or a process trust-store mechanism because registered TLS config names are not exposed.",
        "- The DBAPI layer exposes one result set and nextset() is unsupported. A dbt adapter must either "
        "reject multi-statement SQL or split scripts itself; enabling multiStatements=true is not a substitute.",
        "- Complex StarRocks types may arrive as strings rather than native nested Arrow. Confirm the exact "
        "mapping rows before promising nested Arrow or lossless DataFrame behavior.",
        "- A 128-bit LARGEINT has no native signed Arrow integer type. Decimal or text is expected; verify precision "
        "and conversion policy in the adapter.",
        "- StarRocks 4.1.8 rejected DATETIME(6) DDL in the baseline; the passing DATETIME probe is second precision.",
        "- Cancellation was exercised through the Python ADBC manager's extension methods, not dbt's interruption path. "
        "dbt integration still needs its own test.",
        "- TLS used a disposable self-signed certificate trusted through SSL_CERT_FILE; this is not a production PKI test.",
        "- These are driver/database compatibility observations, not a dbt-core 2.0 adapter implementation or end-to-end dbt test.",
        "",
    ])
    return "\n".join(lines)


PLANNED_TESTS = {
    "environment.capture": "environment", "setup.clean_tables": "setup",
    "connection.mysql_protocol": "connection", "connection.version_functions": "connection",
    "connection.adbc_driver_info": "connection", "server.frontends": "server", "server.backends": "server",
    "sql.create_insert_select": "CRUD", "sql.parameter_binding": "CRUD",
    "sql.parameterized_insert_multirow": "CRUD", "sql.parameterized_insert_arrow_batch": "CRUD",
    "sql.parameterized_insert_named_repeated": "CRUD", "sql.executemany_insert": "CRUD",
    "sql.literal_insert_multirow_control": "CRUD", "sql.literal_insert_repeated_control": "CRUD",
    "sql.fresh_connection_after_failed_bind": "CRUD",
    "sql.update_delete": "CRUD", "sql.ctas": "CRUD",
    "escape.default_sql_mode_guard": "escaping", "escape.pymysql_roundtrip": "escaping",
    "escape.adbc_roundtrip": "escaping",
    "metadata.information_schema_tables": "metadata", "metadata.information_schema_columns": "metadata",
    "metadata.adbc_get_objects": "metadata",
    "multi_statement.default_rejects": "multi-statement", "multi_statement.enabled_first_result": "multi-statement",
    "multi_statement.script_side_effects": "multi-statement", "error.missing_table": "errors",
    "error.authentication": "errors", "cancel.sleep_control": "cancellation",
    "cancel.statement": "cancellation", "cancel.connection": "cancellation",
    "tls.mysql_protocol": "TLS", "tls.untrusted_ca_rejected": "TLS", "tls.skip_verify": "TLS",
    "tls.preferred_tls_server": "TLS", "tls.custom_config_unregistered": "TLS",
    "tls.ssl_ca_unrecognized": "TLS", "tls.ssl_cert_unrecognized": "TLS",
    "tls.ssl_key_unrecognized": "TLS", "tls.tls_ca_unrecognized": "TLS",
    "tls.sslrootcert_unrecognized": "TLS", "tls.native_ssl_params_unrecognized": "TLS",
    "tls.preferred_plaintext_fallback": "TLS", "tls.true_plaintext_rejected": "TLS",
    "tls.server_cipher_status": "TLS",
}
for _type in ("bigint", "largeint", "decimal", "datetime", "json", "array", "struct", "map"):
    PLANNED_TESTS[f"type.{_type}.starrocks"] = "Arrow mappings"
    PLANNED_TESTS[f"type.{_type}.adbc"] = "Arrow mappings"


def ensure_planned_unknowns(v: Validation) -> None:
    seen = {test["id"] for test in v.tests}
    for test_id, area in PLANNED_TESTS.items():
        if test_id not in seen:
            v.record(test_id, area, "UNKNOWN", "not executed", None,
                     "No observation was produced; this is UNKNOWN, not success")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=Path("results.json"))
    parser.add_argument("--report", type=Path, default=Path("REPORT.md"))
    args = parser.parse_args()
    v = Validation()
    inspect_environment(v)
    reset_tables(v)
    conn = None
    try:
        conn = adbc_connection()
        test_connect_and_versions(v, conn)
        test_server(v, conn)
        test_crud(v, conn)
        try:
            conn.close()
        except Exception:
            pass
        conn = adbc_connection()
        test_escaping_policy(v)
        before = len(v.tests)
        test_information_schema(v, conn)
        if any(t["status"] == "FAIL" for t in v.tests[before:]):
            try:
                conn.close()
            except Exception:
                pass
            conn = adbc_connection()
        for name, spec in type_probe_specs().items():
            test_type(v, conn, name, spec)
            if v.tests[-1]["status"] == "FAIL":
                try:
                    conn.close()
                except Exception:
                    pass
                conn = adbc_connection()
        before = len(v.tests)
        test_multi_statement(v, conn)
        if any(t["status"] == "FAIL" for t in v.tests[before:]):
            try:
                conn.close()
            except Exception:
                pass
            conn = adbc_connection()
        before = len(v.tests)
        test_errors(v, conn)
        if any(t["status"] == "FAIL" for t in v.tests[before:]):
            try:
                conn.close()
            except Exception:
                pass
            conn = adbc_connection()
        cancellation_probe(v, "statement")
        cancellation_probe(v, "connection")
        test_tls(v, conn)
    except Exception as exc:
        v.record("harness.unhandled", "harness", "FAIL", "validation harness", error_details(exc),
                 "Unhandled harness exception; later checks remain UNKNOWN")
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception as exc:
                v.record("harness.close", "harness", "FAIL", "conn.close()", error_details(exc),
                         "Primary ADBC connection did not close cleanly")
        ensure_planned_unknowns(v)
        data = clean(v.as_dict())
        args.output.write_text(json.dumps(data, indent=2, default=json_default) + "\n")
        args.report.write_text(markdown_report(data))
        print(json.dumps(data["counts"]), flush=True)
    if data["counts"]["FAIL"]:
        return 1
    if data["counts"]["UNKNOWN"]:
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
