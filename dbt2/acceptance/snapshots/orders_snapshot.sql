{% snapshot orders_snapshot %}
{{ config(target_schema=target.schema ~ '_snapshots', unique_key='id', strategy='check', check_cols=['status'], table_type='PRIMARY', keys=['dbt_scd_id']) }}
select id, customer_id, order_date, amount, status from {{ ref('orders_seed') }}
{% endsnapshot %}
