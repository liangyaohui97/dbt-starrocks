{# StarRocks snapshot strategy overrides. The timestamp/check strategy
   implementations are inherited from dbt Core v2's dbt package. #}

-- funcsign: (list[string]) -> string
{% macro starrocks__snapshot_hash_arguments(args) -%}
  md5(concat_ws('|', {% for arg in args %}coalesce(cast({{ arg }} as char), ''){{ ',' if not loop.last }}{% endfor %}))
{%- endmacro %}
