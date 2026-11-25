# Native dbt 2.0 acceptance project

This small project is executed by [`../scripts/run_acceptance.sh`](<dbt2/scripts/run_acceptance.sh>) against a dbt binary built with the native StarRocks patch. The runner sets `DBT_ALLOW_EXPERIMENTAL_ADAPTERS=true` because StarRocks is not yet in dbt upstream’s non-experimental adapter list.

Coverage:

- profile parsing, `dbt debug`, and native bootstrap of a missing target schema
- seed creation and batched literal loading, including NULL and escaped strings
- view creation and unchanged-view skipping
- contracted PRIMARY KEY table and constraint warnings
- incremental `merge`/PRIMARY KEY upsert, including a second run
- generic data tests
- source freshness using a SQL query, a filtered `loaded_at_field` expression, and warehouse metadata
- snapshot creation and a repeated snapshot run through PRIMARY KEY upserts
- `dbt build` selection and `dbt docs generate`

The runner creates a unique schema name and leaves it in place for inspection. Leave `STARROCKS_PRECREATE_SCHEMA` unset to exercise native schema creation. Set `STARROCKS_PRECREATE_SCHEMA=1` and `PYTHON=/path/to/python-with-pymysql` to pre-create the schema before `dbt debug`. Set `KEEP_ACCEPTANCE_ARTIFACTS=1` to retain target artifacts and logs. Set `STARROCKS_SSL_CA=/path/to/ca.pem` to enable `ssl_verify_cert: true` and export `SSL_CERT_FILE` for the run. It discovers an installed MySQL ADBC library and links it into the `lib/` directory beside the dbt executable; set `ADBC_DRIVER_LIBRARY` to override discovery.

External catalogs, asynchronous `SUBMIT TASK`, OIDC authentication, and production TLS are not covered by this fixture; they require separate environment and driver validation.

## Troubleshooting

- `adapter is not yet supported`: the runner enables `DBT_ALLOW_EXPERIMENTAL_ADAPTERS=true`; keep that opt-in for manual commands.
- `Driver not found: adbc_driver_mysql`: place the library in `lib/` beside the dbt executable, or set `ADBC_DRIVER_LIBRARY` for the runner.
- Timeout profile values may be bare seconds (`10`) or Go durations (`1s`, `500ms`); the adapter normalizes both. The runner accepts `STARROCKS_CONNECT_TIMEOUT` as an optional explicit override.
