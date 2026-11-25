select 'view' as relation_name from {{ ref('iceberg_view') }}
having count(*) <> 1 or min(id) <> 1
