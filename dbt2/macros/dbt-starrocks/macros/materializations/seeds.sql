{# Adapter seed creation and non-bind row loading for dbt Core v2.

   MySQL ADBC 0.8.0 prepares statements successfully but StarRocks rejects
   parameter markers with Error 1295. Render literal INSERTs instead. #}

-- funcsign: () -> integer
{% macro starrocks__get_batch_size() -%}
  {{ return(1000) }}
{%- endmacro %}

-- funcsign: (model, agate_table) -> string
{% macro starrocks__create_csv_table(model, agate_table) -%}
  {% set column_override = model['config'].get('column_types', {}) %}
  {% set quote_seed_column = model['config'].get('quote_columns', none) %}
  {% set engine = config.get('engine', 'OLAP') %}

  {% set sql %}
    create table {{ this.render() }} (
      {% for col_name in agate_table.column_names %}
        {% set inferred_type = adapter.convert_type(agate_table, loop.index0) %}
        {% set type = column_override.get(col_name, inferred_type) %}
        {{ adapter.quote_seed_column(col_name | string, quote_seed_column) }} {{ type }}{{ ',' if not loop.last }}
      {% endfor %}
    )
    {% if engine == 'OLAP' %}
      {{ starrocks__olap_table(false) }}
    {% else %}
      {{ starrocks__other_table() }}
    {% endif %}
  {% endset %}

  {% call statement('_') %}
    {{ sql }}
  {% endcall %}
  {{ return(sql) }}
{%- endmacro %}

-- funcsign: (model, agate_table) -> string
{% macro starrocks__load_csv_rows(model, agate_table) -%}
  {# Backslash escaping below follows MySQL's default SQL mode. Refuse a mode
     where the same literal would decode to different data. #}
  {%- set mode_result = run_query('select @@session.sql_mode as sql_mode') -%}
  {%- if mode_result.rows | length > 0 -%}
    {%- set sql_mode = mode_result[0][0] | default('', true) | upper -%}
    {%- if 'NO_BACKSLASH_ESCAPES' in sql_mode -%}
      {%- do exceptions.raise_compiler_error(
        'Literal seed loading does not support NO_BACKSLASH_ESCAPES. '
        ~ 'Remove it from the session sql_mode or use a driver with working parameter binding.'
      ) -%}
    {%- endif -%}
  {%- endif -%}

  {%- set cols_sql = get_seed_column_quoted_csv(model, agate_table.column_names) -%}
  {%- set first_sql = namespace(value='') -%}
  {%- for chunk in agate_table.rows | batch(get_batch_size()) -%}
    {%- set ns = namespace(row_strs=[]) -%}
    {%- for row in chunk -%}
      {%- set value_ns = namespace(values=[]) -%}
      {%- for value in row -%}
        {%- set value_ns.values = value_ns.values + [starrocks__seed_literal(value)] -%}
      {%- endfor -%}
      {%- set ns.row_strs = ns.row_strs + ['(' ~ (value_ns.values | join(', ')) ~ ')'] -%}
    {%- endfor -%}
    {%- set sql -%}
      insert into {{ this.render() }} ({{ cols_sql }}) values
      {{ ns.row_strs | join(',\n      ') }}
    {%- endset -%}
    {%- do adapter.add_query(sql, abridge_sql_log=true) -%}
    {%- if loop.index0 == 0 -%}
      {%- set first_sql.value = sql -%}
    {%- endif -%}
  {%- endfor -%}
  {{- return(first_sql.value) -}}
{%- endmacro %}

-- funcsign: (ANY) -> string
{% macro starrocks__seed_literal(value) -%}
  {%- if value is none -%}
    NULL
  {%- elif value is boolean -%}
    {{- 'TRUE' if value else 'FALSE' -}}
  {%- elif value is number -%}
    {{- value | string -}}
  {%- else -%}
    '{{- starrocks__escape_seed_string(value) -}}'
  {%- endif -%}
{%- endmacro %}

{# MySQL string literal escaping. Backslashes are doubled before control
   escapes are introduced. Single quotes use standard doubled-quote escaping. #}
-- funcsign: (ANY) -> string
{% macro starrocks__escape_seed_string(value) -%}
  {{- value | string
    | replace('\\', '\\\\')
    | replace("'", "''")
    | replace('\r', '\\r')
    | replace('\n', '\\n')
    | replace('\t', '\\t')
    | replace('\0', '\\0')
    | replace('\x1a', '\\Z')
  -}}
{%- endmacro %}
