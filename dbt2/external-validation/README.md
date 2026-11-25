# Native dbt 2.0 Iceberg REST acceptance

The fixture verifies CTAS, view creation and rerun, incremental append, row contents, and catalog generation on StarRocks 4.1.8-b16342f with MySQL ADBC 0.8.0 and dbt Core 2.0.11. The Docker stack uses Iceberg REST Fixture 1.10.0 and SeaweedFS 4.47. It publishes only the MySQL port on localhost and uses fixture-only S3 credentials inside its private network.

Run from the repository root with a patched dbt binary and its MySQL ADBC library already installed. Use a fresh stack or a different namespace when rerunning.

```bash
docker compose -p dbt2-iceberg-acceptance -f dbt2/external-validation/compose.yml up -d --wait
docker compose -p dbt2-iceberg-acceptance -f dbt2/external-validation/compose.yml exec -T s3 \
  sh -c 'printf "s3.bucket.create -name warehouse\n" | weed shell -master=localhost:9333'
docker compose -p dbt2-iceberg-acceptance -f dbt2/external-validation/compose.yml exec -T starrocks \
  mysql -h 127.0.0.1 -P 9030 -u root < dbt2/external-validation/setup.sql

STARROCKS_HOST=127.0.0.1 STARROCKS_PORT=19031 STARROCKS_SCHEMA=dbt2_external.nested \
  STARROCKS_ICEBERG_VIEWS=1 bash dbt2/external-validation/run.sh /path/to/patched/dbt

docker compose -p dbt2-iceberg-acceptance -f dbt2/external-validation/compose.yml down
```

The setup creates the parent namespace. The adapter creates the missing `dbt2_external.nested` child when `dbt debug` first connects. The test reads all three materializations, checks that the second incremental run appended one row, and verifies that `compile --write-catalog` emits the expected catalog, schema and `id` column for each model.

## Results and server limits

- Full fixture passed, including the second external view run and both data tests.
- The older `tabulario/iceberg-rest:1.6.0` stack passed the table, append, and metadata fixture. Its view DDL returned an unsupported REST endpoint error. With a backend that lacks views, leave `STARROCKS_ICEBERG_VIEWS` unset.
- For Iceberg views, StarRocks 4.1.8 reports `BASE TABLE` in `information_schema.tables`. Runtime relation discovery uses `SHOW CREATE TABLE` to distinguish views. The bulk catalog artifact still reflects the server's metadata type.
- StarRocks returned NULL `UPDATE_TIME` for the tested Iceberg tables. Use field- or query-based freshness for those tables.
