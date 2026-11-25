# dbt-core v2.0.11 StarRocks native adapter implementation report

## Upstream base and artifacts

- Base tag: `v2.0.11`
- Base commit: `32b858a762d6d41c4b254f837fc926587a14c8a2`
- Rust patch: `dbt2/patches/dbt-core-2.0.11.patch`
- Rust patch SHA-256: `1afb22ee3150c8ae399c40dcd8929bcb2fe4dd137742dad3a5d476805059a0b9`
- Patch order: `dbt2/patches/series.txt` -> Rust patch, then `dbt-starrocks-macros.patch`
- Embedded macro package: 23 files, aggregate SHA-256 `c8cb637f0c9513754355e688be70bab05572db8108eb5f7fac159279b22f4966`
- The Rust patch deliberately excludes `crates/dbt-loader/src/dbt_macro_assets/dbt-starrocks/**`; those files are owned solely by the macro patch.

## Implemented native surface

- Added `AdapterType::StarRocks` and `Backend::StarRocks`, mapped to the system-loaded `adbc_driver_mysql` library. The driver is not installed from dbt's CDN.
- Added profile schema, username/pass aliases, catalog default (`default_catalog`), database/schema alias validation, target context, auth dispatch, and dbt-init's explicit manual-profile fallback.
- Auth builds `mysql://<host>:<port>/<catalog>.<schema>`, uses `tls=preferred` by default, `tls=true` with `ssl_verify_cert: true`, and URI durations `timeout`, `readTimeout`, `writeTimeout` (bare integers gain `s`; existing units such as `1s`, `500ms`, and `1m` are preserved). Unsupported OIDC/auth-plugin and `ssl_ca/ssl_cert/ssl_key` inputs fail explicitly; custom CA uses `SSL_CERT_FILE` or system trust.
- Added relation factory/render policy: internal `default_catalog` is omitted, external catalogs render as three backtick-quoted components, and dotted schemas remain one quoted component.
- Added StarRocks-specific metadata adapter and `information_schema` relation lookup for tables, views, materialized views, and external catalogs.
- Added column/type operations for TINYINT/INT/BIGINT/LARGEINT, DECIMAL, DATETIME, JSON/ARRAY/STRUCT/MAP formatting, CHAR/VARCHAR/STRING classification, and seed numeric conversions (decimal -> double, integral -> bigint, float -> double).
- MySQL ADBC decimal metadata is normalized from `decimal256(40,s)` / `sql.precision=40` to StarRocks `DECIMAL(38,s)`; scale is preserved.
- Added typed custom configs: `keys`, `partition_by_init`, `distributed_by`, `properties`, `microbatch_use_dynamic_overwrite`, `indexes` and legacy `indexs`, `partition_type`, `refresh_method`, `on_table_exists`, `on_view_exists`.
- Incremental strategies: append, merge, insert_overwrite, dynamic_overwrite, microbatch, default; DeleteInsert is not advertised.
- Added a per-engine successful-only capability cache and `select current_version()` probe. Probe errors and unknown versions fail closed. Dotted release prefixes ignore suffixes such as `-b16342f`.
- Added SQL dialect/static-analysis fallback, seed column casing, relation type mapping, and exhaustive adapter capability arms required by the workspace.

## Validation

Passed:

- `cargo fmt --all`
- `cargo check -p dbt-main` (rerun successfully after the timeout fix)
- Focused StarRocks tests: **13 passed, 0 failed** across dbt-auth, dbt-schemas, and dbt-adapter, including bare-integer and already-suffixed timeout duration regressions (final log: `/tmp/starrocks-focused-release-final.log`).
- Final Rust + macro patch series applies cleanly to a fresh v2.0.11 clone.
- Driver validation evidence is in `dbt2/driver-validation/results.json`: StarRocks 4.1.8 + MySQL ADBC 0.8.0, literal CRUD/query/TLS/type probes, and literal seed escaping.

Full dbt-adapter baseline comparison:

- Patched: **1514 passed, 24 failed, 1 ignored** (`/tmp/starrocks-fulltests.log`)
- Pristine v2.0.11: **1514 passed, 24 failed, 1 ignored** (`/tmp/starrocks-clean-fulltests.log`)
- The same 24 tests fail on the clean base. They are existing catalogs.yml-v2/global-state and Databricks behavior-flag failures, not introduced by this patch.

Exact baseline-failing tests:

1. `adapter::adapter_impl::tests::test_databricks_is_uniform_iceberg_view_catalogs_v1_keeps_upstream_checks`
2. `catalog_relation::tests::bigquery_with_catalogs_biglake_override_connection_ok`
3. `catalog_relation::tests::bigquery_with_catalogs_biglake_override_external_volume_err`
4. `catalog_relation::tests::bigquery_with_catalogs_biglake_override_root_and_subpath_at_model_legacy_ok`
5. `catalog_relation::tests::bigquery_with_catalogs_biglake_override_root_at_model_legacy_ok`
6. `catalog_relation::tests::bigquery_with_catalogs_biglake_override_root_at_model_ok`
7. `catalog_relation::tests::bigquery_with_catalogs_biglake_override_storage_uri_ok`
8. `catalog_relation::tests::bigquery_with_catalogs_biglake_override_subpath_at_model_legacy_ok`
9. `catalog_relation::tests::bigquery_with_catalogs_biglake_override_subpath_at_model_ok`
10. `catalog_relation::tests::bigquery_with_catalogs_biglake_remove_base_root_at_model_ok`
11. `catalog_relation::tests::bigquery_with_catalogs_minimal_biglake_ok`
12. `catalog_relation::tests::bigquery_with_catalogs_missing_catalog_name_errors`
13. `catalog_relation::tests::dbx_hms_default_hudi_ok`
14. `catalog_relation::tests::dbx_hms_default_parquet_ok`
15. `catalog_relation::tests::dbx_hms_forbids_adapter_properties`
16. `catalog_relation::tests::dbx_hms_iceberg_delta_ok_per_adapter_surface`
17. `catalog_relation::tests::dbx_hms_model_overrides_integration_file_format_ok`
18. `catalog_relation::tests::dbx_iceberg_with_unselected_catalogs_honors_location_root`
19. `catalog_relation::tests::dbx_model_cannot_override_catalog_type_unity_to_hms`
20. `catalog_relation::tests::dbx_unity_does_not_clobber_model_file_format_when_valid_delta`
21. `catalog_relation::tests::dbx_unity_location_root_blank_rejected`
22. `catalog_relation::tests::dbx_unity_minimal_iceberg_ok`
23. `catalog_relation::tests::dbx_unity_model_can_set_file_format_delta_when_yaml_omits`
24. `catalog_relation::tests::dbx_with_catalogs_but_no_catalog_name_iceberg_returns_managed_default`

## Explicit limitations / follow-ups

- MySQL ADBC 0.8.0 cannot execute binds against StarRocks 4.1.8 (server error 1295, prepared-statement protocol unsupported). The macro package therefore uses a literal seed loader, which passed the end-to-end seed acceptance run.
- Raw Arrow query schemas represent LARGEINT/JSON/ARRAY/STRUCT/MAP as string with `sql.database_type_name=CHAR`, so raw query-schema fidelity for those types is not claimed. Relation metadata uses the DESC/information_schema macro path.
- `freshness_inner` is staged for loaded_at_field-only sources. Acceptance sources using `loaded_at_query` are handled by dbt-freshness outside this metadata adapter.
- Async `SUBMIT TASK` execution/cancellation is not ported.
- Interactive `dbt init` profile setup is not implemented; profiles.yml must be created manually.
- The target schema must exist before the first connection; the v1 unknown-database retry/auto-create path is not yet ported. The acceptance runner can pre-create it with PyMySQL.
- Incremental `incremental_predicates`/`predicates` are explicitly rejected by the final macro package for append/merge/default/insert_overwrite/dynamic_overwrite (microbatch inherits the rejection). Live external-catalog DDL remains unvalidated.

## Acceptance result

The final debug CLI passed the complete acceptance suite against StarRocks 4.1.8: `dbt debug`, seed, table/view/incremental models, data tests, `loaded_at_query` source freshness, two consecutive snapshots, a second incremental run, `dbt build`, and `dbt docs generate`. Repeated snapshots use a `dbt_scd_id` PRIMARY KEY table and INSERT upserts; staging uses plain CTAS so target key configuration is not inherited. Full details are in `dbt2/acceptance/RESULTS.md`.

Acceptance also established:

- dbt v2 requires the experimental adapter opt-in.
- `adbc_driver_mysql` must be installed where the dbt executable can load it; the acceptance runner places it in a sibling `lib/` directory.
- The acceptance timeout bug (`1s` becoming `1ss`) is fixed and covered by regression tests.
- The target StarRocks schema must preexist; the acceptance runner now supports PyMySQL bootstrap.

## Release binary

Final CLI build succeeded with `cargo build --release -p dbt-sa-cli` after forcing `dbt-loader` recompilation for the confirmed final embedded macros (log: `/tmp/starrocks-cli-release-confirmed-final.log`). Binary: `/tmp/dbt-core-2.0.11/target/release/dbt` (149 MiB, timestamp 2026-11-25 21:10); `--version` reports `dbt-oss 2.0.11`; SHA-256 is `f18cf8acc3af2a2d04181676b8541e8483ff8ba4a7d2f1863d13caeeeba97071`. Full end-to-end acceptance passed on both the matching debug CLI and the final release CLI, including two consecutive snapshots.
