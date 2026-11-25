{# StarRocks OLAP table DDL shared by tables, seeds and incrementals. #}

-- funcsign: () -> struct{table_type: string, keys: optional[list[string]]}
{% macro starrocks__olap_table_type_and_keys() -%}
  {%- set table_type = config.get('table_type', 'DUPLICATE') | upper -%}
  {%- set keys = config.get('keys') -%}
  {%- set materialized = config.get('materialized', none) -%}
  {%- set unique_key = config.get('unique_key', none) -%}

  {%- if materialized == 'snapshot' -%}
    {%- set configured_columns = config.get('snapshot_table_column_names') or {} -%}
    {%- set snapshot_scd_id = configured_columns.get('dbt_scd_id') or 'dbt_scd_id' -%}
    {%- set explicit_table_type = config.get('table_type') -%}
    {%- if explicit_table_type is not none and explicit_table_type | upper != 'PRIMARY' -%}
      {%- do exceptions.raise_compiler_error(
        'Snapshot tables require table_type=PRIMARY so repeated snapshots can upsert on dbt_scd_id.'
      ) -%}
    {%- endif -%}
    {%- set configured_keys = config.get('keys') -%}
    {%- if configured_keys is string -%}{%- set configured_keys = [configured_keys] -%}{%- endif -%}
    {%- if configured_keys is not none and configured_keys | length > 0 and configured_keys != [snapshot_scd_id] -%}
      {%- do exceptions.raise_compiler_error(
        'Snapshot tables require keys=[dbt_scd_id]; other key configurations cannot upsert snapshot rows.'
      ) -%}
    {%- endif -%}
    {%- set table_type = 'PRIMARY' -%}
    {%- set keys = [snapshot_scd_id] -%}
  {%- elif materialized == 'incremental' and unique_key is not none -%}
    {%- set table_type = 'PRIMARY' -%}
    {%- set keys = unique_key if unique_key is sequence and unique_key is not mapping and unique_key is not string else [unique_key] -%}
  {%- endif -%}

  {%- set contract_config = config.get('contract') -%}
  {%- set explicit_table_type = config.get('table_type') -%}
  {%- set table_type_allows_pk = explicit_table_type is none or (explicit_table_type | upper) == 'PRIMARY' -%}
  {%- if contract_config and contract_config.enforced and keys is none and table_type_allows_pk -%}
    {%- set ns = namespace(table_type=table_type, keys=none) -%}
    {%- for constraint in model.get('constraints', []) or [] -%}
      {%- if constraint.type == 'primary_key' and constraint.columns and ns.keys is none -%}
        {%- set ns.table_type = 'PRIMARY' -%}
        {%- set ns.keys = constraint.columns -%}
      {%- endif -%}
    {%- endfor -%}

    {%- if ns.keys is none -%}
      {%- set pk_cols = [] -%}
      {%- for col_name, col_info in (model.get('columns', {}) or {}).items() -%}
        {%- for con in col_info.get('constraints', []) or [] -%}
          {%- if con.type == 'primary_key' -%}{%- do pk_cols.append(col_name) -%}{%- endif -%}
        {%- endfor -%}
      {%- endfor -%}
      {%- if pk_cols -%}
        {%- set ns.table_type = 'PRIMARY' -%}
        {%- set ns.keys = pk_cols -%}
      {%- endif -%}
    {%- endif -%}
    {%- set table_type = ns.table_type -%}
    {%- set keys = ns.keys -%}
  {%- endif -%}

  {%- if keys is string -%}
    {%- set keys = [keys] -%}
  {%- endif -%}
  {%- do return({'table_type': table_type, 'keys': keys}) -%}
{%- endmacro %}

-- funcsign: (bool) -> string
{% macro starrocks__olap_table(is_create_table_as) -%}
  {%- set is_create_table = is_create_table_as is none or not is_create_table_as -%}
  {%- set type_and_keys = starrocks__olap_table_type_and_keys() -%}
  {%- set table_type = type_and_keys['table_type'] -%}
  {%- set keys = type_and_keys['keys'] -%}
  {%- set partition_by = config.get('partition_by') -%}
  {%- set partition_by_init = config.get('partition_by_init') -%}
  {%- set order_by = config.get('order_by') -%}
  {%- set partition_type = config.get('partition_type', 'RANGE') -%}
  {%- set buckets = config.get('buckets') -%}
  {%- set distributed_by = config.get('distributed_by') -%}
  {%- set properties = config.get('properties') -%}

  {%- if partition_by is string -%}{%- set partition_by = [partition_by] -%}{%- endif -%}
  {%- if order_by is string -%}{%- set order_by = [order_by] -%}{%- endif -%}
  {%- if distributed_by is string -%}{%- set distributed_by = [distributed_by] -%}{%- endif -%}

  {% if is_create_table %}engine = OLAP{% endif %}

  {% if keys is not none %}
    {% if table_type == 'DUPLICATE' %}
      duplicate key ({% for item in keys %}{{ item }}{{ ',' if not loop.last }}{% endfor %})
    {% elif table_type == 'PRIMARY' %}
      primary key ({% for item in keys %}{{ item }}{{ ',' if not loop.last }}{% endfor %})
    {% elif table_type == 'UNIQUE' %}
      unique key ({% for item in keys %}{{ item }}{{ ',' if not loop.last }}{% endfor %})
    {% else %}
      {% do exceptions.raise_compiler_error('"' ~ table_type ~ '" is not supported') %}
    {% endif %}
  {% elif table_type != 'DUPLICATE' %}
    {% do exceptions.raise_compiler_error('"' ~ table_type ~ '" must set "keys"') %}
  {% endif %}

  {% if partition_by is not none %}
    {{ starrocks__partition_by(partition_type, partition_by, partition_by_init) }}
  {% endif %}

  {% if distributed_by is not none %}
    distributed by hash ({% for item in distributed_by %}{{ item }}{{ ',' if not loop.last }}{% endfor %})
    {% if buckets is not none %}
      buckets {{ buckets }}
    {% elif adapter.is_before_version('2.5.7') %}
      {% do exceptions.raise_compiler_error('[buckets] must be set before StarRocks 2.5.7') %}
    {% endif %}
  {% elif adapter.is_before_version('3.1.0') %}
    {% do exceptions.raise_compiler_error('[distributed_by] must be set before StarRocks 3.1.0') %}
  {% endif %}

  {% if order_by is not none %}
    order by ({% for item in order_by %}{{ item }}{{ ',' if not loop.last }}{% endfor %})
  {% endif %}

  {% if properties %}
    properties (
      {% for key, value in properties.items() %}
        "{{ key }}" = "{{ value }}"{{ ',' if not loop.last }}
      {% endfor %}
    )
  {% endif %}
{%- endmacro %}

-- funcsign: () -> string
{% macro starrocks__other_table() -%}
  engine = {{ config.get('engine') }}
  {% set properties = config.get('properties') %}
  {% if properties %}
    properties (
      {% for key, value in properties.items() %}
        "{{ key }}" = "{{ value }}"{{ ',' if not loop.last }}
      {% endfor %}
    )
  {% endif %}
{%- endmacro %}

-- funcsign: (string, list[string], optional[list[string]]) -> string
{% macro starrocks__partition_by(p_type, cols, init) -%}
  {% if p_type == 'Expr' %}
    {% if cols | length != 1 %}
      {% do exceptions.raise_compiler_error(
        'The number of partition_by parameters for expression partition should be 1'
      ) %}
    {% endif %}
    partition by {{ cols[0] }}
  {% elif cols is not none %}
    partition by {{ p_type }} ({% for col in cols %}{{ col }}{{ ',' if not loop.last }}{% endfor %})(
      {% if init is not none %}{% for row in init %}{{ row }}{{ ',' if not loop.last }}{% endfor %}{% endif %}
    )
  {% endif %}
{%- endmacro %}

-- funcsign: () -> string
{% macro starrocks__external_table() -%}
  {% set partition_by = config.get('partition_by') %}
  {% set partition_type = config.get('partition_type', 'Expr') %}
  {% set partition_by_init = config.get('partition_by_init') %}
  {% if partition_by is string %}{% set partition_by = [partition_by] %}{% endif %}
  {% if partition_by is not none %}
    {{ starrocks__partition_by(partition_type, partition_by, partition_by_init) }}
  {% endif %}
  {% set properties = config.get('properties') %}
  {% if properties %}
    properties (
      {% for key, value in properties.items() %}
        "{{ key }}" = "{{ value }}"{{ ',' if not loop.last }}
      {% endfor %}
    )
  {% endif %}
{%- endmacro %}
