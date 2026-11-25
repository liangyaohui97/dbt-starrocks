"""Structural checks for the native dbt 2.0 acceptance project."""

import csv
from pathlib import Path
import subprocess

import yaml


ACCEPTANCE = Path(__file__).resolve().parents[2] / "acceptance"
RUNNER = Path(__file__).resolve().parents[2] / "scripts" / "run_acceptance.sh"


def test_acceptance_project_has_core_materializations():
    project = yaml.safe_load((ACCEPTANCE / "dbt_project.yml").read_text(encoding="utf-8"))
    schema = yaml.safe_load((ACCEPTANCE / "models" / "schema.yml").read_text(encoding="utf-8"))

    assert project["profile"] == "starrocks_dbt2_acceptance"
    assert project["config-version"] == 2
    assert project["seeds"]["starrocks_dbt2_acceptance"]["+quote_columns"] is True
    assert (ACCEPTANCE / "seeds" / "orders_seed.csv").is_file()
    snapshot = (ACCEPTANCE / "snapshots" / "orders_snapshot.sql").read_text(encoding="utf-8")
    assert "target.schema ~ '_snapshots'" in snapshot
    assert "table_type='PRIMARY'" in snapshot
    assert "keys=['dbt_scd_id']" in snapshot

    models = {model["name"] for model in schema["models"]}
    assert {"orders_table", "orders_incremental"} <= models
    contracted = next(model for model in schema["models"] if model["name"] == "orders_table")
    assert contracted["config"]["contract"]["enforced"] is True

    sources = yaml.safe_load((ACCEPTANCE / "models" / "sources.yml").read_text(encoding="utf-8"))
    source_tables = {table["name"]: table for table in sources["sources"][0]["tables"]}
    assert source_tables["orders_seed"]["config"]["loaded_at_query"] == "select current_timestamp()"
    field_source = source_tables["orders_seed_by_field"]
    assert field_source["identifier"] == "orders_seed"
    assert field_source["config"]["loaded_at_field"] == "cast(order_date as datetime)"
    assert field_source["config"]["freshness"]["filter"] == "id <= 2"
    metadata_source = source_tables["orders_seed_by_metadata"]
    assert metadata_source["identifier"] == "orders_seed"
    assert metadata_source["config"].keys() == {"freshness"}


def test_seed_fixture_covers_null_and_escaped_strings():
    with (ACCEPTANCE / "seeds" / "orders_seed.csv").open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))

    assert len(rows) == 4
    assert rows[1]["note"] == "O'Reilly"
    assert rows[2]["note"] == "path\\to\nfile"
    assert rows[3]["order_date"] == ""
    assert rows[3]["note"] == ""


def test_acceptance_runner_is_executable_and_validates_arguments():
    assert RUNNER.stat().st_mode & 0o111
    result = subprocess.run(
        [str(RUNNER)],
        check=False,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    assert result.returncode == 2
    assert "usage:" in result.stderr
