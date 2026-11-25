CREATE EXTERNAL CATALOG IF NOT EXISTS iceberg_catalog PROPERTIES (
  'type' = 'iceberg',
  'iceberg.catalog.type' = 'rest',
  'iceberg.catalog.uri' = 'http://iceberg-rest:8181',
  'iceberg.catalog.warehouse' = 'warehouse',
  'iceberg.catalog.rest.nested-namespace-enabled' = 'true',
  'aws.s3.access_key' = 'dbt2-fixture',
  'aws.s3.secret_key' = 'dbt2-local-fixture-only',
  'aws.s3.endpoint' = 'http://s3:9000',
  'aws.s3.enable_path_style_access' = 'true',
  'aws.s3.region' = 'us-east-1'
);
CREATE DATABASE IF NOT EXISTS iceberg_catalog.dbt2_external;
