select 'table' as relation_name from {{ ref('iceberg_table') }}
having count(*) <> 1 or min(id) <> 1
union all
select 'append' as relation_name from {{ ref('iceberg_append') }}
having count(*) <> 2 or min(id) <> 1 or max(id) <> 1
