{{ config(materialized='table', table_type='PRIMARY', keys=['id'], distributed_by=['id'], buckets=3) }}
select id, customer_id, order_date, amount, status from {{ ref('orders_seed') }}
