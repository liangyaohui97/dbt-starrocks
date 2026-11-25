select id, customer_id, order_date, amount, status from {{ ref('orders_seed') }}
