{# Compatibility dispatch for Core v2's default snapshot materialization. The
   StarRocks materialization issues these two statements separately. #}

-- funcsign: (relation, relation, list[string]) -> string
{% macro starrocks__snapshot_merge_sql(target, source, insert_cols) -%}
  {{ starrocks__snapshot_merge_sql_update(target, source, insert_cols) }};
  {{ starrocks__snapshot_merge_sql_insert(target, source, insert_cols) }};
{%- endmacro %}
