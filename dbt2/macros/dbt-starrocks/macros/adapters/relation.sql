{# StarRocks relation operations for dbt Core v2. #}

-- funcsign: (relation) -> string
{% macro starrocks__drop_relation(relation) -%}
  {% call statement('drop_relation', auto_begin=False) %}
    {% if relation.is_materialized_view %}
      drop materialized view if exists {{ relation }};
    {% else %}
      drop {{ relation.type }} if exists {{ relation }};
    {% endif %}
  {% endcall %}
{%- endmacro %}

-- funcsign: (relation, relation) -> string
{% macro starrocks__rename_relation(from_relation, to_relation) -%}
  {% call statement('rename_relation') %}
    {% if from_relation.is_materialized_view and to_relation.is_materialized_view %}
      alter materialized view {{ from_relation }} rename {{ to_relation.identifier }};
    {% elif from_relation.is_table and to_relation.is_table %}
      alter table {{ from_relation }} rename {{ to_relation.identifier }};
    {% elif from_relation.is_view and to_relation.is_view %}
      {% if to_relation.identifier.endswith('__dbt_backup') %}
        drop view if exists {{ from_relation }};
      {% else %}
        {% set results = run_query(
          "select view_definition as sql from "
          ~ starrocks__information_schema(from_relation.database)
          ~ ".views where table_schema='" ~ from_relation.schema
          ~ "' and table_name='" ~ from_relation.identifier ~ "'"
        ) %}
        create view {{ to_relation }} as {{ results[0]['sql'] }};
      {% endif %}
    {% else %}
      {% do exceptions.raise_compiler_error(
        'unsupported rename from ' ~ from_relation.type ~ ' to ' ~ to_relation.type
      ) %}
    {% endif %}
  {% endcall %}
{%- endmacro %}

-- funcsign: (relation, relation) -> string
{% macro starrocks__exchange_relation(first_relation, second_relation) -%}
  {% call statement('exchange_relation') %}
    alter table {{ first_relation }} swap with `{{ second_relation.identifier }}`;
  {% endcall %}
{%- endmacro %}

-- funcsign: (relation) -> string
{% macro starrocks__get_drop_relation_sql(relation) -%}
  {% if relation.is_materialized_view %}
    drop materialized view if exists {{ relation }};
  {% else %}
    drop {{ relation.type }} if exists {{ relation }};
  {% endif %}
{%- endmacro %}
