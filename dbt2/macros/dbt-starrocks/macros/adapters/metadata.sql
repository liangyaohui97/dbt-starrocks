{# StarRocks metadata macros for dbt Core v2. #}

-- funcsign: (relation) -> list[relation]
{% macro starrocks__list_relations_without_caching(schema_relation) -%}
  {%- set catalog = starrocks__external_catalog(schema_relation.database) -%}
  {% call statement('list_relations_without_caching', fetch_result=True) %}
    {%- if catalog is not none %}
    select
      '{{ catalog }}' as "database",
      tbl.table_name as name,
      tbl.table_schema as "schema",
      case
        when tbl.table_type in ('BASE TABLE', 'TABLE') then 'table'
        when tbl.table_type = 'VIEW' then 'view'
        when tbl.table_type = 'MATERIALIZED VIEW' then 'materialized_view'
        when tbl.table_type = 'SYSTEM VIEW' then 'system_view'
        else 'unknown'
      end as table_type
    from `{{ catalog }}`.information_schema.tables tbl
    where tbl.table_schema = '{{ schema_relation.schema }}'
    {%- else %}
    select
      null as "database",
      tbl.table_name as name,
      tbl.table_schema as "schema",
      case
        when tbl.table_type in ('BASE TABLE', 'TABLE') then 'table'
        when tbl.table_type = 'VIEW' and mv.table_name is null then 'view'
        when tbl.table_type = 'VIEW' and mv.table_name is not null then 'materialized_view'
        when tbl.table_type = 'SYSTEM VIEW' then 'system_view'
        else 'unknown'
      end as table_type
    from information_schema.tables tbl
    left join default_catalog.information_schema.materialized_views mv
      on tbl.table_schema = mv.table_schema
      and tbl.table_name = mv.table_name
    where tbl.table_schema = '{{ schema_relation.schema }}'
    {%- endif %}
  {% endcall %}
  {{ return(load_result('list_relations_without_caching').table) }}
{%- endmacro %}

-- funcsign: (relation, list[string]) -> agate_table
{% macro starrocks__get_catalog(information_schema, schemas) -%}
  {{ return(starrocks__get_catalog_for_filter(information_schema, starrocks__catalog_schemas_filter(schemas))) }}
{%- endmacro %}

-- funcsign: (relation, list[relation]) -> agate_table
{% macro starrocks__get_catalog_relations(information_schema, relations) -%}
  {{ return(starrocks__get_catalog_for_filter(information_schema, starrocks__catalog_relations_filter(relations))) }}
{%- endmacro %}

-- funcsign: (relation) -> agate_table
{% macro starrocks__get_catalog_for_single_relation(relation) -%}
  {% set information_schema = api.Relation.create(
      database=relation.database,
      schema='information_schema',
      identifier=none,
      type=none
  ) %}
  {{ return(starrocks__get_catalog_relations(information_schema, [relation])) }}
{%- endmacro %}

-- funcsign: (relation, string) -> agate_table
{% macro starrocks__get_catalog_for_filter(information_schema, where_clause) -%}
  {%- set catalog = starrocks__external_catalog(information_schema.database) -%}
  {%- set schema_name = starrocks__information_schema(catalog) -%}
  {%- set database_value = ("'" ~ catalog ~ "'") if catalog is not none else "''" -%}
  {%- set query -%}
    with tables as (
      select
        {{ database_value }} as "table_database",
        table_schema,
        table_name,
        case
          when table_type in ('BASE TABLE', 'TABLE') then 'table'
          when table_type = 'VIEW' then 'view'
          else table_type
        end as table_type,
        table_comment,
        cast('' as varchar) as table_owner
      from {{ schema_name }}.tables
      {{ where_clause }}
    ),
    columns as (
      select
        {{ database_value }} as "table_database",
        table_schema as "table_schema",
        table_name as "table_name",
        column_name as "column_name",
        cast(ordinal_position as bigint) as "column_index",
        data_type as "column_type",
        column_comment
      from {{ schema_name }}.columns
      {{ where_clause }}
    )
    select
        columns.table_database,
        columns.table_schema,
        columns.table_name,
        tables.table_type,
        tables.table_comment,
        tables.table_owner,
        columns.column_name,
        columns.column_index,
        columns.column_type,
        columns.column_comment
    from tables
    join columns
      on tables.table_schema = columns.table_schema
      and tables.table_name = columns.table_name
    where tables.table_schema not in ('information_schema', '__statistics__')
    order by columns.table_schema, columns.table_name, columns.column_index
  {%- endset -%}
  {{ return(run_query(query)) }}
{%- endmacro %}

-- funcsign: (list[string]) -> string
{% macro starrocks__catalog_schemas_filter(schemas) -%}
  {% if schemas | length == 0 %}
    {{ return('where 1 = 0') }}
  {% endif %}
  {{ return("where table_schema in ('" ~ (schemas | join("', '")) ~ "')") }}
{%- endmacro %}

-- funcsign: (list[relation]) -> string
{% macro starrocks__catalog_relations_filter(relations) -%}
  {% if relations | length == 0 %}
    {{ return('where 1 = 0') }}
  {% endif %}
  {% set predicates = [] %}
  {% for relation in relations %}
    {% if not relation.schema %}
      {% do exceptions.raise_compiler_error('get_catalog_relations requires each relation to have a schema') %}
    {% endif %}
    {% set predicate = "table_schema = '" ~ relation.schema ~ "'" %}
    {% if relation.identifier %}
      {% set predicate = predicate ~ " and table_name = '" ~ relation.identifier ~ "'" %}
    {% endif %}
    {% do predicates.append('(' ~ predicate ~ ')') %}
  {% endfor %}
  {{ return('where ' ~ (predicates | join(' or '))) }}
{%- endmacro %}

-- funcsign: (relation, string) -> agate_table
{% macro starrocks__check_schema_exists(information_schema, schema) -%}
  {% set query %}
    select count(*)
    from {{ starrocks__information_schema(information_schema.database) }}.schemata
    where schema_name = '{{ schema }}'
  {% endset %}
  {{ return(run_query(query)) }}
{%- endmacro %}

-- funcsign: (string) -> agate_table
{% macro starrocks__list_schemas(database) -%}
  {% set query %}
    select distinct schema_name as name
    from {{ starrocks__information_schema(database) }}.schemata
  {% endset %}
  {{ return(run_query(query)) }}
{%- endmacro %}

-- funcsign: (relation) -> optional[string]
{% macro starrocks__get_table_model(relation) -%}
  {% call statement('get_table_model', fetch_result=True) %}
    select table_model
    from information_schema.tables_config
    where table_schema = '{{ relation.schema }}'
      and table_name = '{{ relation.identifier }}'
  {% endcall %}
  {% set rows = load_result('get_table_model').table.rows %}
  {{ return(rows[0][0] if rows | length > 0 else none) }}
{%- endmacro %}

-- funcsign: (optional[string]) -> string
{% macro starrocks__information_schema(database) -%}
  {% set catalog = starrocks__external_catalog(database) %}
  {% if catalog is not none %}
    {{ return('`' ~ catalog ~ '`.information_schema') }}
  {% endif %}
  {{ return('information_schema') }}
{%- endmacro %}
