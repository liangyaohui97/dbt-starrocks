# Native dbt 2.0 acceptance results

Run date: 2026-11-25 (Asia/Shanghai)

## Tested identities

| Component | Identity |
|---|---|
| dbt CLI | `dbt-oss 2.0.11`, built from the patched `dbt-sa-cli` crate; release SHA-256 `f18cf8acc3af2a2d04181676b8541e8483ff8ba4a7d2f1863d13caeeeba97071` |
| Upstream base | `v2.0.11`, commit `32b858a762d6d41c4b254f837fc926587a14c8a2` |
| StarRocks | `4.1.8-b16342f` |
| StarRocks image | `starrocks/allin1-ubuntu@sha256:9e529a11d3cfa878cf95b025376bb7cce06db56a9e3854537a33a52c7af568a4` |
| MySQL ADBC | `0.8.0`, source `d9b0313fbaab00dbf40774ae0490242f54aa4872` |
| Driver SHA-256 | `83dbef062949bf17cb059c052b4af337395fdb4c975401d87bd71f773091ebcc` |
| Host | macOS 26.6.2 arm64, Python 3.12.11 |

## Command

The acceptance runner was executed with `DBT_ALLOW_EXPERIMENTAL_ADAPTERS=true`, verified TLS (`SSL_CERT_FILE` pointing at the disposable test CA), and `STARROCKS_PRECREATE_SCHEMA=1` because the native adapter does not yet port the v1 auto-create-schema fallback. The final release test schema was `dbt2_acceptance_1795612248`. Both the matching debug and release CLIs passed the complete suite.

## Results

| Command | Result |
|---|---|
| `dbt debug` | PASS |
| `dbt seed --full-refresh` | PASS — 1 seed |
| `dbt run` | PASS — view, contracted PRIMARY KEY table, incremental model |
| `dbt test` | PASS — 2 data tests |
| `dbt source freshness` | PASS — `loaded_at_query` returned current timestamp |
| `dbt snapshot` (initial) | PASS — PRIMARY KEY snapshot table created |
| second `dbt snapshot` | PASS — existing target updated through INSERT-upsert |
| second `dbt run --select orders_incremental` | PASS — existing incremental target discovered and updated |
| `dbt build --select orders_incremental+` | PASS |
| `dbt docs generate` | PASS — docs and catalog artifacts generated |

Expected warnings only:

- StarRocks PRIMARY KEY constraints are not enforced by the warehouse.
- The freshness timestamp has no timezone; dbt assumes UTC.
- Static analysis is disabled for this experimental adapter, so docs omit column lineage.

Retained release artifacts from this run are under `acceptance-artifacts-dbt2_acceptance_1795612248/` (git-ignored).
