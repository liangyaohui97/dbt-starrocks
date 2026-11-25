{# StarRocks view materialization for dbt Core v2. #}

-- funcsign: (relation, string) -> string
{% macro starrocks__create_view_as(relation, sql) -%}
  {%- set sql_header = config.get('sql_header', none) -%}
  {%- set on_view_exists = config.get('on_view_exists', none) -%}
  {{ sql_header if sql_header is not none }}
  {% set contract_config = config.get('contract') %}
  {% if contract_config and contract_config.enforced %}
    {{ get_assert_columns_equivalent(sql) }}
  {% endif %}
  {% if on_view_exists == 'replace' %}
    create or replace view {{ relation }} as {{ sql }};
  {% else %}
    create view {{ relation }} as {{ sql }};
  {% endif %}
{%- endmacro %}

-- funcsign: (relation) -> optional[string]
{% macro starrocks__stored_view_definition_internal(relation) -%}
  {% set result = run_query(
    "select view_definition as view_def from "
    ~ starrocks__information_schema(relation.database)
    ~ ".views where table_schema='" ~ relation.schema
    ~ "' and table_name='" ~ relation.identifier ~ "'"
  ) %}
  {% if result.rows | length > 0 %}
    {{ return(result[0]['view_def']) }}
  {% endif %}
  {{ return(none) }}
{%- endmacro %}

-- funcsign: (relation) -> optional[string]
{% macro starrocks__stored_view_definition_external(relation) -%}
  {% set result = run_query('show create view ' ~ relation) %}
  {% if result.rows | length == 0 %}
    {{ return(none) }}
  {% endif %}
  {{ return(modules.re.sub('\\s*PROPERTIES\s*\([^)]*\)', '', result[0][1])) }}
{%- endmacro %}

-- funcsign: (relation) -> optional[string]
{% macro starrocks__stored_view_definition(relation) -%}
  {% if starrocks__external_catalog(relation.database) is none %}
    {{ return(starrocks__stored_view_definition_internal(relation)) }}
  {% endif %}
  {{ return(starrocks__stored_view_definition_external(relation)) }}
{%- endmacro %}

{% materialization view, adapter='starrocks' %}
  {%- set existing_relation = load_cached_relation(this) -%}
  {%- set target_relation = this.incorporate(type='view') -%}
  {%- set on_view_exists = config.get('on_view_exists', none) -%}
  {%- set grant_config = config.get('grants') -%}
  {%- set wrong_type_backup = none -%}

  {{ run_hooks(pre_hooks, inside_transaction=False) }}
  {{ run_hooks(pre_hooks, inside_transaction=True) }}

  {% if existing_relation is not none and not existing_relation.is_view %}
    {% set wrong_type_backup = make_backup_relation(target_relation, existing_relation.type) %}
    {{ drop_relation_if_exists(load_cached_relation(wrong_type_backup)) }}
    {{ adapter.rename_relation(existing_relation, wrong_type_backup) }}
    {% set existing_relation = none %}
  {% endif %}

  {% if existing_relation is none %}
    {% call statement('main') %}
      {{ starrocks__create_view_as(target_relation, sql) }}
    {% endcall %}
  {% elif should_full_refresh() %}
    {% if on_view_exists != 'replace' %}
      {{ adapter.drop_relation(existing_relation) }}
    {% endif %}
    {% call statement('main') %}
      {{ starrocks__create_view_as(target_relation, sql) }}
    {% endcall %}
  {% else %}
    {# Build a candidate so StarRocks canonicalizes both definitions before
       comparison. This preserves dependent MVs when the view is unchanged. #}
    {% set intermediate_relation = make_intermediate_relation(target_relation) %}
    {{ drop_relation_if_exists(load_cached_relation(intermediate_relation)) }}
    {% call statement('main') %}
      {{ starrocks__create_view_as(intermediate_relation, sql) }}
    {% endcall %}
    {% set existing_def = starrocks__stored_view_definition(existing_relation) %}
    {% set candidate_def = starrocks__stored_view_definition(intermediate_relation) %}
    {{ drop_relation_if_exists(intermediate_relation) }}

    {% if existing_def is not none and existing_def == candidate_def %}
      {{ store_raw_result(name='main', message='skip ' ~ target_relation, code='skip', rows_affected='-1') }}
    {% elif on_view_exists == 'replace' %}
      {% call statement('main') %}
        {{ starrocks__create_view_as(target_relation, sql) }}
      {% endcall %}
    {% else %}
      {{ adapter.drop_relation(existing_relation) }}
      {% call statement('main') %}
        {{ starrocks__create_view_as(target_relation, sql) }}
      {% endcall %}
    {% endif %}
  {% endif %}

  {{ run_hooks(post_hooks, inside_transaction=True) }}
  {% set should_revoke = should_revoke(existing_relation, full_refresh_mode=true) %}
  {% do apply_grants(target_relation, grant_config, should_revoke=should_revoke) %}
  {% do persist_docs(target_relation, model) %}
  {{ adapter.commit() }}
  {% if wrong_type_backup is not none %}
    {{ drop_relation_if_exists(wrong_type_backup) }}
  {% endif %}
  {{ run_hooks(post_hooks, inside_transaction=False) }}
  {{ return({'relations': [target_relation]}) }}
{% endmaterialization %}
