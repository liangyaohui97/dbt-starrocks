{# Incremental strategy SQL and validation for the adapter. #}

-- funcsign: (string, struct{target_relation: relation, temp_relation: relation, unique_key: optional[list[string]], dest_columns: list[base_column], incremental_predicates: optional[any]}) -> list[string]
{% macro starrocks__normalize_incremental_predicates(strategy, arg_dict) -%}
  {% set raw = arg_dict.get('incremental_predicates') %}
  {% if raw is none %}
    {{ return([]) }}
  {% endif %}
  {% if raw is string %}
    {% set items = [raw] %}
  {% else %}
    {% set items = raw %}
  {% endif %}
  {% set predicates = [] %}
  {% for item in items %}
    {% set trimmed = (item ~ '') | trim %}
    {% if trimmed %}
      {% if 'dbt_internal_dest' in (trimmed | lower) %}
        {% do exceptions.raise_compiler_error(
          "The '" ~ strategy ~ "' incremental strategy on StarRocks cannot evaluate "
          ~ "'DBT_INTERNAL_DEST' in incremental_predicates because StarRocks has no SQL MERGE statement. "
          ~ "Filter source rows using bare column names or 'DBT_INTERNAL_SOURCE'."
        ) %}
      {% endif %}
      {% do predicates.append(trimmed) %}
    {% endif %}
  {% endfor %}
  {{ return(predicates) }}
{%- endmacro %}

-- funcsign: (relation, relation, list[base_column], list[string]) -> string
{% macro starrocks__get_filtered_insert_into_sql(target_relation, temp_relation, dest_columns, predicates) -%}
  {% set dest_cols_csv = get_quoted_csv(dest_columns | map(attribute='name')) %}
  insert into {{ target_relation }} ({{ dest_cols_csv }})
  (
    select {{ dest_cols_csv }}
    from {{ temp_relation }} as DBT_INTERNAL_SOURCE
    {% if predicates %}
    where
      {% for predicate in predicates -%}
        ({{ predicate }}){% if not loop.last %} and {% endif %}
      {%- endfor %}
    {% endif %}
  )
{%- endmacro %}

-- funcsign: (struct{target_relation: relation, temp_relation: relation, unique_key: optional[list[string]], dest_columns: list[base_column], incremental_predicates: optional[any]}) -> string
{% macro starrocks__get_incremental_append_sql(arg_dict) -%}
  {% set predicates = starrocks__normalize_incremental_predicates('append', arg_dict) %}
  {% do return(starrocks__get_filtered_insert_into_sql(
    arg_dict['target_relation'], arg_dict['temp_relation'], arg_dict['dest_columns'], predicates
  )) %}
{%- endmacro %}

-- funcsign: (struct{target_relation: relation, temp_relation: relation, unique_key: optional[list[string]], dest_columns: list[base_column], incremental_predicates: optional[any]}) -> string
{% macro starrocks__get_incremental_merge_sql(arg_dict) -%}
  {# The server has no MERGE. INSERT into a PRIMARY KEY table is an upsert. #}
  {% set predicates = starrocks__normalize_incremental_predicates('merge', arg_dict) %}
  {% do return(starrocks__get_filtered_insert_into_sql(
    arg_dict['target_relation'], arg_dict['temp_relation'], arg_dict['dest_columns'], predicates
  )) %}
{%- endmacro %}

-- funcsign: (struct{target_relation: relation, temp_relation: relation, unique_key: optional[list[string]], dest_columns: list[base_column], incremental_predicates: optional[any]}) -> string
{% macro starrocks__get_incremental_default_sql(arg_dict) -%}
  {% set predicates = starrocks__normalize_incremental_predicates('default', arg_dict) %}
  {% do return(starrocks__get_filtered_insert_into_sql(
    arg_dict['target_relation'], arg_dict['temp_relation'], arg_dict['dest_columns'], predicates
  )) %}
{%- endmacro %}

-- funcsign: (struct{target_relation: relation, temp_relation: relation, unique_key: optional[list[string]], dest_columns: list[base_column], incremental_predicates: optional[any]}) -> string
{% macro starrocks__get_incremental_insert_overwrite_sql(arg_dict) -%}
  {% set predicates = starrocks__normalize_incremental_predicates('insert_overwrite', arg_dict) %}
  {% do return(starrocks__get_overwrite_sql(
    arg_dict['target_relation'], arg_dict['temp_relation'], arg_dict['dest_columns'], false, predicates
  )) %}
{%- endmacro %}

-- funcsign: (struct{target_relation: relation, temp_relation: relation, unique_key: optional[list[string]], dest_columns: list[base_column], incremental_predicates: optional[any]}) -> string
{% macro starrocks__get_incremental_dynamic_overwrite_sql(arg_dict) -%}
  {% set predicates = starrocks__normalize_incremental_predicates('dynamic_overwrite', arg_dict) %}
  {% if adapter.is_before_version('3.4.0') %}
    {% do exceptions.raise_compiler_error(
      '[dynamic_overwrite] is only available from server 3.4.0 onwards'
    ) %}
  {% endif %}
  {% do return(starrocks__get_overwrite_sql(
    arg_dict['target_relation'], arg_dict['temp_relation'], arg_dict['dest_columns'], true, predicates
  )) %}
{%- endmacro %}

-- funcsign: (struct{target_relation: relation, temp_relation: relation, unique_key: optional[list[string]], dest_columns: list[base_column], incremental_predicates: optional[any]}) -> string
{% macro starrocks__get_incremental_microbatch_sql(arg_dict) -%}
  {% if config.get('microbatch_use_dynamic_overwrite', false) %}
    {% do return(starrocks__get_incremental_dynamic_overwrite_sql(arg_dict)) %}
  {% endif %}
  {% do return(starrocks__get_incremental_insert_overwrite_sql(arg_dict)) %}
{%- endmacro %}

-- funcsign: (relation, relation, list[base_column], bool, optional[list[string]]) -> string
{% macro starrocks__get_overwrite_sql(target_relation, temp_relation, dest_columns, is_dynamic_overwrite, predicates=[]) -%}
  {% set overwrite_type = 'TRUE' if is_dynamic_overwrite else 'FALSE' %}
  {% set dest_cols_csv = get_quoted_csv(dest_columns | map(attribute='name')) %}
  insert /*+SET_VAR(dynamic_overwrite = {{ overwrite_type }})*/ overwrite {{ target_relation }} ({{ dest_cols_csv }})
  (
    select {{ dest_cols_csv }}
    from {{ temp_relation }} as DBT_INTERNAL_SOURCE
    {% if predicates %}
    where
      {% for predicate in predicates -%}
        ({{ predicate }}){% if not loop.last %} and {% endif %}
      {%- endfor %}
    {% endif %}
  )
{%- endmacro %}


-- funcsign: (config) -> optional[list[string]]
{% macro starrocks__get_incremental_unique_key(model_config) -%}
  {% set unique_key = model_config.get('unique_key') %}
  {% if unique_key is none %}
    {{ return(none) }}
  {% endif %}
  {% if unique_key is string %}
    {{ return([unique_key]) }}
  {% endif %}
  {{ return(unique_key) }}
{%- endmacro %}

-- funcsign: (config) -> string
{% macro starrocks__incremental_table_type(model_config) -%}
  {{ return(starrocks__olap_table_type_and_keys()['table_type']) }}
{%- endmacro %}

-- funcsign: (config) -> none
{% macro starrocks__validate_microbatch_config(model_config) -%}
  {% for key in ['event_time', 'begin', 'batch_size'] %}
    {% if not model_config.get(key) %}
      {% do exceptions.raise_compiler_error(
        "The 'microbatch' incremental strategy requires the '" ~ key ~ "' configuration to be set."
      ) %}
    {% endif %}
  {% endfor %}
{%- endmacro %}

-- funcsign: (config) -> none
{% macro starrocks__validate_append_config(model_config) -%}
  {% if starrocks__incremental_table_type(model_config) != 'DUPLICATE' %}
    {% do exceptions.raise_compiler_error(
      "The 'append' incremental strategy requires a DUPLICATE KEY table, but this model builds a "
      ~ starrocks__incremental_table_type(model_config) ~ " KEY table. "
      ~ "Use incremental_strategy='merge' to upsert."
    ) %}
  {% endif %}
{%- endmacro %}

-- funcsign: (config) -> none
{% macro starrocks__validate_merge_config(model_config) -%}
  {% if starrocks__incremental_table_type(model_config) != 'PRIMARY' %}
    {% do exceptions.raise_compiler_error(
      "The 'merge' incremental strategy requires a PRIMARY KEY table. Set 'unique_key', "
      ~ "table_type='PRIMARY' with 'keys', or an enforced contract with a primary_key constraint."
    ) %}
  {% endif %}
  {% for key in ['merge_update_columns', 'merge_exclude_columns'] %}
    {% if model_config.get(key) %}
      {% do exceptions.raise_compiler_error(
        "The 'merge' incremental strategy does not support '" ~ key ~ "' on StarRocks. "
        ~ "StarRocks has no MERGE statement; the upsert matches on the table's PRIMARY KEY alone."
      ) %}
    {% endif %}
  {% endfor %}
{%- endmacro %}

-- funcsign: (config) -> none
{% macro starrocks__log_default_strategy_notice(model_config) -%}
  {% set msg %}
    {% if model_config.get('incremental_strategy') %}
      incremental_strategy='default'
    {% else %}
      No incremental_strategy is set, so 'default' is used. It
    {% endif %} will be deprecated in a future release ({{ model.unique_id }}).
    Its behaviour depends on the table type. Set incremental_strategy='merge' for a
    PRIMARY KEY table or 'append' for a DUPLICATE KEY table.
  {% endset %}
  {% do log(msg, info=true) %}
{%- endmacro %}

-- funcsign: (config, bool) -> string
{% macro starrocks__validate_get_incremental_strategy(model_config, is_external=false) -%}
  {% set strategy = model_config.get('incremental_strategy') or 'default' %}
  {% set strategies = adapter.valid_incremental_strategies() %}
  {% if strategy not in strategies %}
    {% do exceptions.raise_compiler_error(
      'Invalid incremental strategy provided: ' ~ strategy
      ~ ". Expected one of: '" ~ (strategies | join("', '")) ~ "'"
    ) %}
  {% endif %}
  {% if is_external and strategy == 'merge' %}
    {% do exceptions.raise_compiler_error(
      "The 'merge' incremental strategy is not supported for models in an external catalog. "
      ~ "Use 'insert_overwrite' or 'dynamic_overwrite'."
    ) %}
  {% endif %}
  {% if strategy == 'default' %}
    {% do starrocks__log_default_strategy_notice(model_config) %}
  {% elif strategy == 'microbatch' %}
    {% do starrocks__validate_microbatch_config(model_config) %}
  {% elif strategy == 'append' and not is_external %}
    {% do starrocks__validate_append_config(model_config) %}
  {% elif strategy == 'merge' %}
    {% do starrocks__validate_merge_config(model_config) %}
  {% endif %}
  {{ return(strategy) }}
{%- endmacro %}

-- funcsign: (string, relation) -> none
{% macro starrocks__validate_incremental_target_table_type(strategy, relation) -%}
  {% set allowed = {
    'append': ['DUP_KEYS'],
    'merge': ['PRIMARY_KEYS', 'UNIQUE_KEYS']
  }.get(strategy) %}
  {% if allowed is none %}
    {{ return(none) }}
  {% endif %}
  {% set actual = starrocks__get_table_model(relation) %}
  {% if actual is not none and actual not in allowed %}
    {% do exceptions.raise_compiler_error(
      "The '" ~ strategy ~ "' incremental strategy requires " ~ relation
      ~ " to be a " ~ (allowed | join(' or ')) ~ " table, but it is a " ~ actual
      ~ " table. Rebuild it with dbt run --full-refresh."
    ) %}
  {% endif %}
{%- endmacro %}
