{# StarRocks column introspection for dbt Core v2. #}

-- funcsign: (relation) -> list[api.column]
{% macro starrocks__get_columns_in_relation(relation) -%}
  {# An unqualified information_schema resolves in the session's current catalog. #}
  {%- set catalog = starrocks__external_catalog(relation.database) -%}
  {%- set information_schema = ('`' ~ catalog ~ '`.information_schema') if catalog is not none else 'information_schema' -%}
  {% call statement('get_columns_in_relation', fetch_result=True) %}
    select
        column_name,
        data_type,
        character_maximum_length,
        numeric_precision,
        numeric_scale
    from {{ information_schema }}.columns
    where table_name = '{{ relation.identifier }}'
      {% if relation.schema %}
      and table_schema = '{{ relation.schema }}'
      {% endif %}
    order by ordinal_position
  {% endcall %}

  {% set table = load_result('get_columns_in_relation').table %}
  {% if not table.rows %}
    {{ return([]) }}
  {% endif %}

  {# information_schema reports complex types as array/struct/map. DESCRIBE has
     the full StarRocks type (including element and field types). Keep the
     replacement in Jinja: Core v2 Relation objects do not expose the v1
     init_type_map/get_type_by_desc Python methods. #}
  {% call statement('desc_columns_in_relation', fetch_result=True) %}
    desc {{ relation }}
  {% endcall %}
  {% set desc_table = load_result('desc_columns_in_relation').table %}
  {{ return(starrocks__sql_convert_columns_in_relation(relation, table, desc_table)) }}
{%- endmacro %}

-- funcsign: (relation, agate_table, agate_table) -> list[api.column]
{% macro starrocks__sql_convert_columns_in_relation(relation, table, desc_table) -%}
  {% set columns = [] %}
  {% for row in table %}
    {% set ns = namespace(dtype=row[1]) %}
    {% if row[1] in ['array', 'struct', 'map'] %}
      {% for desc_row in desc_table %}
        {% if desc_row[0] == row[0] %}
          {% set ns.dtype = desc_row[1] %}
        {% endif %}
      {% endfor %}
    {% endif %}
    {% do columns.append(api.Column(row[0], ns.dtype, row[2], row[3], row[4])) %}
  {% endfor %}
  {{ return(columns) }}
{%- endmacro %}
