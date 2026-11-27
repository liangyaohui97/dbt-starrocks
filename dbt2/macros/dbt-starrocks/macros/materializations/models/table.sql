{# StarRocks table materialization for dbt Core v2. #}

{% materialization table, adapter='starrocks' %}
  {%- set target_relation = this.incorporate(type='table') -%}
  {%- set properties = config.get('properties', {}) -%}
  {%- set catalog = config.get('catalog', target.catalog | default('default_catalog')) -%}
  {%- set database = config.get('database') or target_relation.schema -%}
  {%- set on_table_exists = config.get('on_table_exists', 'replace') -%}
  {%- set is_external = false -%}

  {% if catalog != 'default_catalog' %}
    {% if not catalog or not database %}
      {% do exceptions.raise_compiler_error("External tables require both 'catalog' and 'database'") %}
    {% endif %}
    {% set is_external = true %}
    {% set target_relation = api.Relation.create(
      database=catalog,
      schema=database,
      identifier=target_relation.identifier,
      type='table'
    ) %}
    {% set existing_relation = load_relation(target_relation) %}
  {% else %}
    {% set existing_relation = load_cached_relation(this) %}
  {% endif %}

  {% if on_table_exists == 'swap' and is_external %}
    {% do exceptions.raise_compiler_error(
      "on_table_exists='swap' is only supported for tables in default_catalog"
    ) %}
  {% endif %}

  {% set grant_config = config.get('grants') %}
  {{ run_hooks(pre_hooks, inside_transaction=False) }}
  {{ run_hooks(pre_hooks, inside_transaction=True) }}

  {% if existing_relation is not none and existing_relation.is_table and on_table_exists == 'swap' %}
    {% set tmp_relation = make_temp_relation(target_relation).incorporate(type='table') %}
    {{ drop_relation_if_exists(tmp_relation) }}
    {% call statement('main') %}
      {{ starrocks__create_table_as(false, tmp_relation, sql, is_external) }}
    {% endcall %}
    {{ starrocks__exchange_relation(target_relation, tmp_relation) }}
    {{ drop_relation_if_exists(tmp_relation) }}
  {% elif existing_relation is none %}
    {% call statement('main') %}
      {{ starrocks__create_table_as(false, target_relation, sql, is_external) }}
    {% endcall %}
  {% elif on_table_exists == 'append' %}
    {% call statement('main') %}
      insert into {{ target_relation }} {{ sql }}
    {% endcall %}
  {% elif on_table_exists == 'ignore' %}
    {{ store_raw_result(name='main', message='skip ' ~ target_relation, code='skip', rows_affected='-1') }}
  {% elif should_full_refresh() or on_table_exists == 'replace' %}
    {{ adapter.drop_relation(existing_relation) }}
    {% call statement('main') %}
      {{ starrocks__create_table_as(false, target_relation, sql, is_external) }}
    {% endcall %}
  {% else %}
    {% do exceptions.raise_compiler_error(
      "Unknown on_table_exists strategy: '" ~ on_table_exists
      ~ "'. Valid options: 'replace', 'swap', 'append', 'ignore'"
    ) %}
  {% endif %}

  {{ run_hooks(post_hooks, inside_transaction=True) }}
  {% set should_revoke = should_revoke(
    existing_relation is not none and existing_relation.is_table,
    full_refresh_mode=true
  ) %}
  {% do apply_grants(target_relation, grant_config, should_revoke=should_revoke) %}
  {% do persist_docs(target_relation, model) %}
  {{ adapter.commit() }}
  {{ run_hooks(post_hooks, inside_transaction=False) }}
  {{ return({'relations': [target_relation]}) }}
{% endmaterialization %}

-- funcsign: (bool, relation, string, bool) -> string
{% macro starrocks__create_table_as(temporary, relation, sql, is_external=false) -%}
  {%- set sql_header = config.get('sql_header', none) -%}
  {%- set engine = config.get('engine', 'OLAP') -%}
  {%- set indexes = config.get('indexs', config.get('indexes', [])) -%}
  {{ sql_header if sql_header is not none }}

  {%- set contract_config = config.get('contract') -%}
  {%- if contract_config and contract_config.enforced -%}
    {{ get_assert_columns_equivalent(sql) }}
    {# CTAS cannot carry column definitions. Render constraints only for dbt's
       standard unsupported/unenforced warnings. #}
    {%- do adapter.render_raw_columns_constraints(raw_columns=model['columns']) -%}
    {%- do adapter.render_raw_model_constraints(raw_constraints=model['constraints']) -%}
  {%- endif -%}

  create table {{ relation }}
  {% if indexes | length > 0 %} (
    {% for index in indexes %}
      {% set raw_cols = index.get('columns') %}
      {% set columns = (raw_cols | join(', ')) if (raw_cols is sequence and raw_cols is not string) else raw_cols %}
      index idx_{{ columns | replace(' ', '') | replace(',', '_') }} ({{ columns }}) using bitmap{{ ',' if not loop.last }}
    {% endfor %}
  ) {% endif %}

  {% if is_external %}
    {{ starrocks__external_table() }}
  {% elif engine == 'OLAP' %}
    {{ starrocks__olap_table(true) }}
  {% else %}
    {% do exceptions.raise_compiler_error(
      '"ENGINE = ' ~ engine ~ '" does not support, currently only supports OLAP'
    ) %}
  {% endif %}
  as {{ sql }}
{%- endmacro %}
