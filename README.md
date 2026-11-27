# dbt-starrocks (dbt Core 2.0 Native Adapter)

This repository hosts the native Rust/ADBC StarRocks adapter patch series, embedded Jinja macro package, unit tests, and live StarRocks 4.1.8 + Iceberg REST verification suites targeting `dbt-labs/dbt` `v2.0.11`.

The legacy Python `dbt-starrocks` v1 adapter has been retired from `main`. Historical v1 releases remain available in git history and on PyPI for dbt Core 1.x.

## Quick start

```bash
export DBT_ALLOW_EXPERIMENTAL_ADAPTERS=true
git clone --depth 1 --branch v2.0.11 https://github.com/dbt-labs/dbt.git ../dbt-core-v2

# Validate and apply the cumulative patch series
python3 dbt2/scripts/apply_dbt2_patch.py ../dbt-core-v2 --check
python3 dbt2/scripts/apply_dbt2_patch.py ../dbt-core-v2

# Build the native CLI
cd ../dbt-core-v2
cargo build --release -p dbt-sa-cli
```

Install the community MySQL ADBC driver (`dbc install mysql=0.8.0`), then run the acceptance and feature matrix suites against StarRocks:

```bash
bash dbt2/scripts/run_acceptance.sh ../dbt-core-v2/target/release/dbt
bash dbt2/scripts/run_feature_matrix.sh ../dbt-core-v2/target/release/dbt
```

## Documentation and evidence

- [dbt2/MIGRATION.md](dbt2/MIGRATION.md) for upgrading existing dbt Core 1.x StarRocks projects to dbt Core 2.0.
- [dbt2/README.md](dbt2/README.md) for architecture, profile options, and build steps.
- [dbt2/patches/implementation-report.md](dbt2/patches/implementation-report.md) for patch SHA-256s, Rust/Python test coverage, and implementation details.
- [dbt2/acceptance/RESULTS.md](dbt2/acceptance/RESULTS.md) for live StarRocks 4.1.8 acceptance and feature matrix results.
- [dbt2/external-validation/README.md](dbt2/external-validation/README.md) for Iceberg REST external catalog acceptance.
- [dbt2/driver-validation/REPORT.md](dbt2/driver-validation/REPORT.md) for MySQL ADBC 0.8.0 driver probe results.
