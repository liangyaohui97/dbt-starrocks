{# StarRocks snapshot materialization for dbt Core v2. StarRocks has no
   MERGE, so updates and inserts are issued as separate statements. #}

-- funcsign: (timestamp) -> string
{% macro starrocks__snapshot_string_as_time(timestamp) -%}
  {{ return("str_to_date('" ~ timestamp ~ "', '%Y-%m-%d %T')") }}
{%- endmacro %}

-- funcsign: (model, bool, string|list[string]) -> tuple[bool, list[string]]
{% macro starrocks__snapshot_check_all_get_existing_columns(node, target_exists, check_cols_config) -%}
  {% if check_cols_config == 'all' %}
    {% set query_columns = get_columns_in_query(node['compiled_code']) %}
  {% elif check_cols_config is iterable and (check_cols_config | length) > 0 %}
    {% set query_columns = get_columns_in_query(
      'select ' ~ (check_cols_config | join(', ')) ~ ' from (' ~ node['compiled_code'] ~ ') subq'
    ) %}
  {% else %}
    {% do exceptions.raise_compiler_error('Invalid value for check_cols: ' ~ check_cols_config) %}
  {% endif %}
  {% if not target_exists %}
    {{ return([false, query_columns]) }}
  {% endif %}
  {% set target_relation = adapter.get_relation(
    database=node.database, schema=node.schema, identifier=node.alias
  ) %}
  {% set existing_cols = adapter.get_columns_in_relation(target_relation) | map(attribute='name') | list %}
  {% set ns = namespace(column_added=false, intersection=[]) %}
  {% for col in query_columns %}
    {% if col in existing_cols %}
      {% do ns.intersection.append(adapter.quote(col)) %}
    {% else %}
      {% set ns.column_added = true %}
    {% endif %}
  {% endfor %}
  {{ return([ns.column_added, ns.intersection]) }}
{%- endmacro %}

-- funcsign: () -> struct{dbt_scd_id: string, dbt_change_type: string, dbt_valid_to: string, dbt_valid_from: string, dbt_updated_at: string, dbt_is_deleted: string}
{% macro starrocks__snapshot_columns() -%}
  {% set defaults = get_snapshot_table_column_names() %}
  {% set configured = config.get('snapshot_table_column_names', {}) %}
  {% do return(namespace(
    dbt_scd_id=configured.get('dbt_scd_id') or defaults.dbt_scd_id,
    dbt_change_type=configured.get('dbt_change_type') or 'dbt_change_type',
    dbt_valid_to=configured.get('dbt_valid_to') or defaults.dbt_valid_to,
    dbt_valid_from=configured.get('dbt_valid_from') or defaults.dbt_valid_from,
    dbt_updated_at=configured.get('dbt_updated_at') or defaults.dbt_updated_at,
    dbt_is_deleted=configured.get('dbt_is_deleted') or defaults.dbt_is_deleted
  )) %}
{%- endmacro %}

-- funcsign: (string, string, strategy) -> string
{% macro starrocks__snapshot_order_scd_id_first(build_sql, source_sql, strategy) -%}
  {# Core's build_snapshot_table uses select *, so schema introspection of the
     wrapped SQL can lose the expanded source columns. Read the original model
     SQL and project every source and snapshot metadata column explicitly. #}
  {% set columns = starrocks__snapshot_columns() %}
  {% set source_names = get_columns_in_query(source_sql) %}
  {% set ordered = namespace(names=[columns.dbt_scd_id], seen=[columns.dbt_scd_id | lower]) %}
  {% for name in source_names %}
    {% if name | lower not in ordered.seen %}
      {% set ordered.names = ordered.names + [name] %}
      {% set ordered.seen = ordered.seen + [name | lower] %}
    {% endif %}
  {% endfor %}
  {% for name in [columns.dbt_updated_at, columns.dbt_valid_from, columns.dbt_valid_to] %}
    {% if name | lower not in ordered.seen %}
      {% set ordered.names = ordered.names + [name] %}
      {% set ordered.seen = ordered.seen + [name | lower] %}
    {% endif %}
  {% endfor %}
  {% if strategy.hard_deletes != 'ignore' and columns.dbt_is_deleted | lower not in ordered.seen %}
    {% set ordered.names = ordered.names + [columns.dbt_is_deleted] %}
  {% endif %}
  {{ return('select ' ~ get_quoted_csv(ordered.names) ~ ' from (' ~ build_sql ~ ') as _dbt_snapshot') }}
{%- endmacro %}

-- funcsign: (relation, relation, list[string]) -> string
{% macro starrocks__snapshot_merge_sql_update(target, source, insert_cols) -%}
  {# PRIMARY KEY tables upsert on INSERT. StarRocks does not support
     UPDATE with JOIN/derived tables, and DUPLICATE KEY tables cannot update. #}
  {% set columns = starrocks__snapshot_columns() %}
  {% set insert_cols_csv = insert_cols | join(', ') %}
  insert into {{ target }} ({{ insert_cols_csv }})
  select {% for column in insert_cols %}DBT_INTERNAL_SOURCE.{{ column }}{{ ',' if not loop.last }}{% endfor %}
  from {{ source }} as DBT_INTERNAL_SOURCE
  where DBT_INTERNAL_SOURCE.{{ columns.dbt_change_type }} in ('update', 'delete')
{%- endmacro %}

-- funcsign: (relation, relation, list[string]) -> string
{% macro starrocks__snapshot_merge_sql_insert(target, source, insert_cols) -%}
  {% set columns = starrocks__snapshot_columns() %}
  {% set insert_cols_csv = insert_cols | join(', ') %}
  insert into {{ target }} ({{ insert_cols_csv }})
  select {% for column in insert_cols %}DBT_INTERNAL_SOURCE.{{ column }}{{ ',' if not loop.last }}{% endfor %}
  from {{ source }} as DBT_INTERNAL_SOURCE
  where DBT_INTERNAL_SOURCE.{{ columns.dbt_change_type }} = 'insert'
{%- endmacro %}

-- funcsign: (relation) -> none
{% macro starrocks__post_snapshot(staging_relation) -%}
  {{ drop_relation_if_exists(staging_relation) }}
{%- endmacro %}

{% materialization snapshot, adapter='starrocks' %}
  {%- set target_table = model.get('alias', model.get('name')) -%}
  {%- set strategy_name = config.get('strategy') -%}
  {%- set unique_key = config.get('unique_key') -%}
  {%- set grant_config = config.get('grants') -%}
  {%- set staging_table = none -%}

  {% if not adapter.check_schema_exists(model.database, model.schema) %}
    {% set schema_relation = api.Relation.create(
      database=model.database,
      schema=model.schema,
      identifier=none,
      type=none
    ) %}
    {% do create_schema(schema_relation) %}
  {% endif %}

  {% set target_relation_exists, target_relation = get_or_create_relation(
    database=model.database, schema=model.schema, identifier=target_table, type='table'
  ) %}
  {% if not target_relation.is_table %}
    {% do exceptions.relation_wrong_type(target_relation, 'table') %}
  {% endif %}

  {{ run_hooks(pre_hooks, inside_transaction=false) }}
  {{ run_hooks(pre_hooks, inside_transaction=true) }}
  {% set strategy = strategy_dispatch(strategy_name)(
    model, 'snapshotted_data', 'source_data', model['config'], target_relation_exists
  ) %}
  {% set columns = starrocks__snapshot_columns() %}

  {% if not target_relation_exists %}
    {% set build_sql = build_snapshot_table(strategy, model['compiled_code']) %}
    {% set build_sql = starrocks__snapshot_order_scd_id_first(build_sql, model['compiled_code'], strategy) %}
    {% call statement('main') %}
      {{ create_table_as(false, target_relation, build_sql) }}
    {% endcall %}
  {% else %}
    {{ adapter.assert_valid_snapshot_target_given_strategy(target_relation, columns, strategy) }}
    {% set staging_sql = snapshot_staging_table(strategy, sql, target_relation) %}
    {# Staging is a plain CTAS table. Calling create_table_as here would inherit
       the snapshot target's PRIMARY/keys config and require dbt_scd_id first. #}
    {% set staging_table = make_temp_relation(target_relation).incorporate(type='table') %}
    {{ drop_relation_if_exists(staging_table) }}
    {% call statement('build_snapshot_staging_relation') %}
      create table {{ staging_table }} as {{ staging_sql }}
    {% endcall %}
    {% do adapter.expand_target_column_types(from_relation=staging_table, to_relation=target_relation) %}

    {% set remove_columns = [
      'dbt_change_type', 'DBT_CHANGE_TYPE', 'dbt_unique_key', 'DBT_UNIQUE_KEY'
    ] %}
    {% if unique_key is sequence and unique_key is not string %}
      {% for key in strategy.unique_key %}
        {% do remove_columns.append('dbt_unique_key_' ~ loop.index | string) %}
        {% do remove_columns.append('DBT_UNIQUE_KEY_' ~ loop.index | string) %}
      {% endfor %}
    {% endif %}
    {% set missing_columns = adapter.get_missing_columns(staging_table, target_relation)
      | rejectattr('name', 'in', remove_columns) | list %}
    {% do create_columns(target_relation, missing_columns) %}
    {% set source_columns = adapter.get_columns_in_relation(staging_table)
      | rejectattr('name', 'in', remove_columns) | list %}
    {% set quoted_source_columns = source_columns | map(attribute='quoted') | list %}
    {% call statement('main') %}
      {{ starrocks__snapshot_merge_sql_update(target_relation, staging_table, quoted_source_columns) }}
    {% endcall %}
    {% call statement('main') %}
      {{ starrocks__snapshot_merge_sql_insert(target_relation, staging_table, quoted_source_columns) }}
    {% endcall %}
  {% endif %}

  {{ run_hooks(post_hooks, inside_transaction=true) }}
  {% set should_revoke = should_revoke(target_relation_exists, full_refresh_mode=false) %}
  {% do apply_grants(target_relation, grant_config, should_revoke=should_revoke) %}
  {% do persist_docs(target_relation, model) %}
  {{ adapter.commit() }}
  {% if staging_table is not none %}
    {% do post_snapshot(staging_table) %}
  {% endif %}
  {{ run_hooks(post_hooks, inside_transaction=false) }}
  {{ return({'relations': [target_relation]}) }}
{% endmaterialization %}
