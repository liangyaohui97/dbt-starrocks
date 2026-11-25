# dbt Core 2.0 native StarRocks adapter (experimental)

This directory contains the source and integration patch for a **native dbt Core 2.0** StarRocks adapter. It is intentionally separate from the Python adapter in `dbt/adapters/starrocks/`.

> **Status:** experimental and pending upstream acceptance. The native vertical slice passes the black-box acceptance suite on StarRocks 4.1.8; see [acceptance/RESULTS.md](<dbt2/acceptance/RESULTS.md>). Stock dbt Core 2.x does not include StarRocks, and `pip install dbt-starrocks` only supports dbt Core 1.x. Do not install this package expecting it to enable a stock dbt 2.x binary.

## Why a separate implementation?

dbt Core 2.0 is a Rust/ADBC rewrite. It does not load Python `AdapterPlugin` classes. Native adapters are compiled into the dbt monorepo and selected by `type:` in `profiles.yml`. Consequently, this repository keeps two delivery tracks:

| Track | Artifact | Supported dbt |
|---|---|---|
| Python adapter | `dbt-starrocks` on PyPI | `dbt-core>=1.9,<2` |
| Native adapter | upstream patch in this directory | pinned dbt Core 2.0 source |

The native patch uses the community [ADBC Driver for MySQL](https://github.com/adbc-drivers/mysql), because StarRocks speaks the MySQL protocol. Driver compatibility is validated separately in [driver-validation/](<dbt2/driver-validation/README.md>); a driver passing basic MySQL queries is not by itself proof of complete StarRocks support.

## Patch contents

- `patches/dbt-core-2.0.11.patch` — Rust registry, profile/auth, ADBC backend, relation/type/metadata/capability implementation and Rust tests.
- `patches/dbt-starrocks-macros.patch` — embedded `dbt-starrocks` Jinja package for dbt 2.0.
- `patches/implementation-report.md` — exact base commit, checksums, Rust validation, baseline comparison, and limitations.
- `macros/dbt-starrocks/` — readable source copy of the embedded macro package.
- `scripts/apply_dbt2_patch.py` — ordered, cumulative patch validation/application.
- `driver-validation/` — reproducible MySQL ADBC/StarRocks probe and observed results.
- `acceptance/RESULTS.md` — successful end-to-end dbt 2.0 run on StarRocks 4.1.8.

The patch series targets the upstream `v2.0.11` tag (`32b858a762d6d41c4b254f837fc926587a14c8a2`). Rebase and re-run the checks when dbt Core changes.

## Driver validation

The community MySQL ADBC driver was exercised against a digest-pinned StarRocks 4.1.8 container: **53 checks passed, 9 failed, 0 unknown**. Plain MySQL-protocol queries, DDL, literal INSERTs, `information_schema`, and ADBC metadata work. Prepared/bound statements are rejected by StarRocks with Error 1295 (`This command is not supported in the prepared statement protocol yet`), so the native seed materialization uses batched literal INSERTs instead of Core v2 parameter binding.

Observed Arrow mappings need adapter-specific handling: `DECIMAL(38,10)` arrives as `decimal256(40,10)`, `DATETIME` as a second-resolution timestamp, `LARGEINT` as text, and JSON/ARRAY/STRUCT/MAP as text. TLS works with `tls=true` plus CA trust, `tls=skip-verify`, or `tls=preferred`. The native adapter uses `tls=preferred` when `ssl_verify_cert` is unset/false to match v1 local compatibility; this can fall back to plaintext when the server has no TLS. Production deployments should set `ssl_verify_cert: true` with `SSL_CERT_FILE` or system trust. `ssl_ca`/`ssl_cert`/`ssl_key` DSN parameters are not recognized by this driver and are rejected explicitly. Full evidence and reproduction commands are in [driver-validation/REPORT.md](<dbt2/driver-validation/REPORT.md>) and [results.json](<dbt2/driver-validation/results.json>).

## Build a patched dbt binary

Prerequisites:

- Rust toolchain from the target dbt checkout (`rust-toolchain.toml`; upstream currently pins Rust 1.96).
- A Linux, macOS, or Windows host supported by dbt Core 2.0.
- The MySQL ADBC driver, installed with [`dbc install mysql`](https://github.com/adbc-drivers/mysql#installation) or built from source.
- A reachable StarRocks instance for runtime validation.

Minimal profile:

```yaml
starrocks:
  target: dev
  outputs:
    dev:
      type: starrocks
      host: localhost
      port: 9030
      catalog: default_catalog
      schema: analytics
      username: root
      password: ""
      ssl_verify_cert: true
```

`database` is accepted only as a legacy alias equal to `schema`; it is not a second catalog. For a private CA, export `SSL_CERT_FILE` before invoking dbt because the MySQL ADBC driver does not recognize `ssl_ca`.

```bash
# From the dbt-starrocks repository root
export DBT_ALLOW_EXPERIMENTAL_ADAPTERS=true
git clone --depth 1 --branch v2.0.11 https://github.com/dbt-labs/dbt.git ../dbt-core-v2

# Validate the complete series without modifying the checkout
python3 dbt2/scripts/apply_dbt2_patch.py ../dbt-core-v2 --check

# Apply it
python3 dbt2/scripts/apply_dbt2_patch.py ../dbt-core-v2

# Compile the native CLI
cd ../dbt-core-v2
cargo build --release -p dbt-sa-cli
```

The resulting binary is under `target/release/`. dbt ADBC searches system paths and a `lib/` directory beside the executable; it does not read `dbc` manifest directories. The acceptance runner automatically links a discovered `libadbc_driver_mysql` into `target/release/lib/`. For manual runs, place the library there yourself or set `ADBC_DRIVER_LIBRARY` when using the runner.

## Validate

```bash
# Python adapter and patch-tool regressions
python3 -m pytest tests/unit dbt2/tests -q

# In the patched dbt checkout
cargo test -p dbt-adapter-core -p dbt-adbc -p dbt-auth -p dbt-adapter -p dbt-schemas -p dbt-loader
```

A live acceptance run must cover at least `dbt debug`, `dbt seed`, table/view models, incremental strategies, contracts, snapshots, source freshness, catalog generation, and external catalogs.

### Known limitations of the first native slice

- Asynchronous `SUBMIT TASK`, polling, and interrupt-driven `DROP TASK` are not ported; the v1 Python execution interceptor has no direct v2 equivalent.
- OIDC/`openid_token_file` and non-native MySQL auth plugins are rejected explicitly rather than silently downgraded to password auth.
- The MySQL ADBC driver does not support prepared statements on StarRocks 4.1.8, so seeds use escaped literal batches and refuse `NO_BACKSLASH_ESCAPES`.
- Multi-result statements are not supported; each dbt statement must return one result set.
- Source freshness supports `loaded_at_field` (including a filter), `loaded_at_query`, and warehouse `UPDATE_TIME` when dbt reads freshness from metadata. Configure an explicit field or query for Iceberg tables whose catalog returns NULL update times.
- `incremental_predicates`/`predicates` are rejected for append, merge, default, insert_overwrite, and dynamic_overwrite rather than silently ignored.
- Complex types use the driver text representation, and `LARGEINT` requires an explicit conversion policy.
- Driver cancellation is ineffective: `adbc_cancel()` returns immediately while long queries continue. Interrupt-driven cancellation is therefore not supported in this slice.
- The first connection creates a missing target schema after a server-reported unknown-database error. The profile user needs permission to create the schema, or you can provision it before running dbt.
- Live Iceberg REST coverage includes table, view, incremental append and catalog generation in dotted namespaces. Other external catalog types, production PKI and the full StarRocks version matrix require dedicated validation. [Iceberg acceptance](<dbt2/external-validation/README.md>)

### Black-box acceptance fixture

[acceptance/](<dbt2/acceptance/dbt_project.yml>) contains a small project covering seeds, a view, a contracted PRIMARY KEY table, incremental merge/upsert, data tests, a snapshot, a second incremental run, and docs generation.

```bash
dbc install mysql
docker run --rm -d --name starrocks-dbt2 -p 9030:9030 starrocks/allin1-ubuntu:4.1-latest

STARROCKS_HOST=localhost \
STARROCKS_PORT=9030 \
STARROCKS_USERNAME=root \
STARROCKS_ACCEPTANCE_PASSWORD="" \
  dbt2/scripts/run_acceptance.sh ../dbt-core-v2/target/release/dbt
```

The runner selects a unique schema and lets the adapter create it on first connection. The schema is left in place. Set `KEEP_ACCEPTANCE_ARTIFACTS=1` to retain manifests, catalog output, and logs for review.

## Upstream contribution

The intended destination is [`dbt-labs/dbt`](https://github.com/dbt-labs/dbt), following the [native adapter creation guide](https://docs.getdbt.com/guides/adapter-creation-v2). This repository is the development mirror and evidence bundle; it is not a runtime plugin directory for dbt 2.x.
