{# Native asynchronous materialized views for dbt Core v2. #}

-- funcsign: (relation, string) -> string
{% macro starrocks__get_create_materialized_view_as_sql(relation, sql) -%}
  {% set partition_by = config.get('partition_by') %}
  {% set buckets = config.get('buckets') %}
  {% set distributed_by = config.get('distributed_by') %}
  {% set properties = config.get('properties') %}
  {% set refresh_method = config.get('refresh_method', 'manual') %}
  {% if partition_by is string %}{% set partition_by = [partition_by] %}{% endif %}
  {% if distributed_by is string %}{% set distributed_by = [distributed_by] %}{% endif %}

  create materialized view {{ relation }}
  {% if partition_by is not none %}
    partition by ({% for col in partition_by %}{{ col }}{{ ',' if not loop.last }}{% endfor %})
  {% endif %}
  {% if distributed_by is not none %}
    distributed by hash ({% for item in distributed_by %}{{ item }}{{ ',' if not loop.last }}{% endfor %})
    {% if buckets is not none %}buckets {{ buckets }}{% endif %}
  {% elif adapter.is_before_version('3.1.0') %}
    {% do exceptions.raise_compiler_error('[distributed_by] must be set before server 3.1.0') %}
  {% endif %}
  refresh {{ refresh_method }}
  {% if properties %}
    properties (
      {% for key, value in properties.items() %}
        "{{ key }}" = "{{ value }}"{{ ',' if not loop.last }}
      {% endfor %}
    )
  {% endif %}
  as {{ sql }};
{%- endmacro %}

-- funcsign: (relation) -> string
{% macro starrocks__drop_materialized_view(relation) -%}
  drop materialized view if exists {{ relation }};
{%- endmacro %}

-- funcsign: (relation, string) -> string
{% macro starrocks__get_replace_materialized_view_sql(relation, sql) -%}
  {{ starrocks__drop_materialized_view(relation) }}
  {{ starrocks__get_create_materialized_view_as_sql(relation, sql) }}
{%- endmacro %}

{# Kept for v1-parity callers; Core v2 dispatches get_replace_materialized_view_sql. #}
-- funcsign: (relation, string, relation, relation, relation) -> string
{% macro starrocks__get_replace_materialized_view_as_sql(relation, sql, existing_relation, backup_relation, intermediate_relation) -%}
  {{ starrocks__drop_materialized_view(existing_relation) }}
  {{ starrocks__get_create_materialized_view_as_sql(relation, sql) }}
{%- endmacro %}

-- funcsign: (relation) -> string
{% macro starrocks__refresh_materialized_view(relation) -%}
  refresh materialized view {{ relation }};
{%- endmacro %}

-- funcsign: (relation, config) -> none
{% macro starrocks__get_materialized_view_configuration_changes(existing_relation, new_config) -%}
  {{ return(none) }}
{%- endmacro %}

-- funcsign: (relation, string, string, relation, relation, relation) -> string
{% macro starrocks__get_alter_materialized_view_as_sql(
  relation, configuration_changes, sql, existing_relation, backup_relation, intermediate_relation
) -%}
  {{ starrocks__drop_materialized_view(existing_relation) }}
  {{ starrocks__get_create_materialized_view_as_sql(relation, sql) }}
{%- endmacro %}

{% materialization materialized_view, adapter='starrocks' %}
  {% set existing_relation = load_cached_relation(this) %}
  {% set target_relation = this.incorporate(type='materialized_view') %}
  {% set grant_config = config.get('grants') %}

  {{ run_hooks(pre_hooks, inside_transaction=false) }}
  {{ run_hooks(pre_hooks, inside_transaction=true) }}

  {% if existing_relation is none %}
    {% call statement('main') %}
      {{ starrocks__get_create_materialized_view_as_sql(target_relation, sql) }}
    {% endcall %}
  {% elif should_full_refresh() or not existing_relation.is_materialized_view %}
    {{ adapter.drop_relation(existing_relation) }}
    {% call statement('main') %}
      {{ starrocks__get_create_materialized_view_as_sql(target_relation, sql) }}
    {% endcall %}
  {% else %}
    {% call statement('main') %}
      {{ starrocks__refresh_materialized_view(target_relation) }}
    {% endcall %}
  {% endif %}

  {{ run_hooks(post_hooks, inside_transaction=true) }}
  {% set should_revoke = should_revoke(existing_relation, full_refresh_mode=true) %}
  {% do apply_grants(target_relation, grant_config, should_revoke=should_revoke) %}
  {% do persist_docs(target_relation, model) %}
  {{ adapter.commit() }}
  {{ run_hooks(post_hooks, inside_transaction=false) }}
  {{ return({'relations': [target_relation]}) }}
{% endmaterialization %}
