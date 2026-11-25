{{ config(materialized='incremental', incremental_strategy='merge', unique_key=['id'], table_type='PRIMARY', distributed_by=['id'], buckets=3) }}
select id, customer_id, order_date, amount, status from {{ ref('orders_seed') }}
{% if is_incremental() %}
where order_date >= (select max(order_date) from {{ this }})
{% endif %}
