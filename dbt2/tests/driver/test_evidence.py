"""Pin the driver limitations that shape the native adapter implementation."""

import json
from pathlib import Path


RESULTS = Path(__file__).resolve().parents[2] / "driver-validation" / "results.json"


def _tests():
    return {test["id"]: test for test in json.loads(RESULTS.read_text(encoding="utf-8"))["tests"]}


def test_plain_mysql_protocol_works_but_prepared_statements_do_not():
    tests = _tests()
    assert tests["connection.mysql_protocol"]["status"] == "PASS"
    assert tests["sql.create_insert_select"]["status"] == "PASS"
    assert tests["sql.literal_insert_multirow_control"]["status"] == "PASS"
    assert tests["sql.literal_insert_repeated_control"]["status"] == "PASS"
    assert tests["sql.fresh_connection_after_failed_bind"]["status"] == "PASS"

    bind = tests["sql.parameter_binding"]
    assert bind["status"] == "FAIL"
    assert "1295" in bind["evidence"]["message"]
    assert "prepared statement protocol" in bind["evidence"]["message"]


def test_observed_arrow_types_require_adapter_specific_handling():
    tests = _tests()
    columns = tests["metadata.information_schema_columns"]["evidence"]["arrow_schema"]
    assert "ordinal_position: int64" in columns
    assert "sql.database_type_name: 'BIGINT'" in columns

    decimal = tests["type.decimal.adbc"]["evidence"]
    assert "v: decimal256(40, 10)" in decimal["arrow_schema"]
    assert decimal["field_metadata"]["sql.precision"]["bytes_hex"] == "3430"


def test_driver_cancellation_is_a_known_failure():
    tests = _tests()
    assert tests["cancel.statement"]["status"] == "FAIL"
    assert tests["cancel.connection"]["status"] == "FAIL"


def test_tls_option_evidence_matches_native_auth_constraints():
    tests = _tests()
    assert tests["tls.mysql_protocol"]["status"] == "PASS"
    assert tests["tls.skip_verify"]["status"] == "PASS"
    for option in ("ssl_ca", "ssl_cert", "ssl_key"):
        assert tests[f"tls.{option}_unrecognized"]["status"] == "PASS"
