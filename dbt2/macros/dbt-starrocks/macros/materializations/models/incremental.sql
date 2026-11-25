{# Adapter incremental materialization for dbt Core v2. #}

{% materialization incremental, adapter='starrocks' %}
  {%- set unique_key = starrocks__get_incremental_unique_key(config) -%}
  {%- set full_refresh_mode = should_full_refresh() -%}
  {%- set target_relation = this.incorporate(type='table') -%}
  {%- set tmp_relation = make_temp_relation(target_relation).incorporate(type='table') -%}
  {%- set catalog = config.get('catalog', target.catalog | default('default_catalog')) -%}
  {%- set database = config.get('database') or target_relation.schema -%}
  {%- set is_external = false -%}
  {%- set backup_relation = none -%}

  {% if catalog != 'default_catalog' and database %}
    {% set is_external = true %}
    {% set target_relation = api.Relation.create(
      database=catalog, schema=database, identifier=target_relation.identifier, type='table'
    ) %}
    {% set tmp_relation = api.Relation.create(
      database=catalog, schema=database, identifier=tmp_relation.identifier, type='table'
    ) %}
  {% endif %}

  {%- set existing_relation = load_relation(target_relation) -%}
  {%- set incremental_strategy = starrocks__validate_get_incremental_strategy(config, is_external) -%}
  {%- set on_schema_change = incremental_validate_on_schema_change(config.get('on_schema_change'), default='ignore') -%}
  {%- set grant_config = config.get('grants') -%}

  {{ drop_relation_if_exists(tmp_relation) }}
  {{ run_hooks(pre_hooks, inside_transaction=False) }}
  {{ run_hooks(pre_hooks, inside_transaction=True) }}

  {% if existing_relation is none %}
    {% call statement('main') %}
      {{ starrocks__create_table_as(false, target_relation, sql, is_external) }}
    {% endcall %}
  {% elif existing_relation.is_view %}
    {{ adapter.drop_relation(existing_relation) }}
    {% call statement('main') %}
      {{ starrocks__create_table_as(false, target_relation, sql, is_external) }}
    {% endcall %}
  {% elif full_refresh_mode and is_external %}
    {{ adapter.drop_relation(existing_relation) }}
    {% call statement('main') %}
      {{ starrocks__create_table_as(false, target_relation, sql, is_external) }}
    {% endcall %}
  {% elif full_refresh_mode %}
    {% set backup_relation = make_backup_relation(target_relation, 'table') %}
    {{ drop_relation_if_exists(backup_relation) }}
    {% call statement('main') %}
      {{ starrocks__create_table_as(false, backup_relation, sql, false) }}
    {% endcall %}
    {{ starrocks__exchange_relation(target_relation, backup_relation) }}
  {% else %}
    {% if not is_external %}
      {% do starrocks__validate_incremental_target_table_type(incremental_strategy, existing_relation) %}
    {% endif %}
    {% call statement('create_tmp_relation') %}
      {{ starrocks__create_table_as(true, tmp_relation, sql, is_external) }}
    {% endcall %}
    {% do adapter.expand_target_column_types(from_relation=tmp_relation, to_relation=target_relation) %}
    {% set dest_columns = process_schema_changes(on_schema_change, tmp_relation, existing_relation) %}
    {% if not dest_columns %}
      {% set dest_columns = adapter.get_columns_in_relation(existing_relation) %}
    {% endif %}
    {% set incremental_predicates = config.get('predicates', none) or config.get('incremental_predicates', none) %}
    {% set strategy_sql_macro_func = adapter.get_incremental_strategy_macro(context, incremental_strategy) %}
    {% set strategy_arg_dict = {
      'target_relation': target_relation,
      'temp_relation': tmp_relation,
      'unique_key': unique_key,
      'dest_columns': dest_columns,
      'incremental_predicates': incremental_predicates
    } %}
    {% call statement('main') %}
      {{ strategy_sql_macro_func(strategy_arg_dict) }}
    {% endcall %}
  {% endif %}

  {{ drop_relation_if_exists(tmp_relation) }}
  {{ run_hooks(post_hooks, inside_transaction=True) }}
  {% set target_relation = target_relation.incorporate(type='table') %}
  {% set should_revoke = should_revoke(
    existing_relation is not none and existing_relation.is_table, full_refresh_mode
  ) %}
  {% do apply_grants(target_relation, grant_config, should_revoke=should_revoke) %}
  {% do persist_docs(target_relation, model) %}
  {{ adapter.commit() }}
  {% if backup_relation is not none %}
    {{ drop_relation_if_exists(backup_relation) }}
  {% endif %}
  {{ run_hooks(post_hooks, inside_transaction=False) }}
  {{ return({'relations': [target_relation]}) }}
{% endmaterialization %}
