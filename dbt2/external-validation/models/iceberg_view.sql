{{ config(materialized='view') }}
select id from {{ ref('iceberg_table') }}
