{# Catalog helpers shared by relation rendering and metadata macros. #}

-- funcsign: () -> string
{% macro starrocks__catalog_for() -%}
  {{ return(config.get('catalog', target.catalog | default('default_catalog'))) }}
{%- endmacro %}

-- funcsign: () -> bool
{% macro starrocks__is_internal_catalog() -%}
  {{ return(starrocks__catalog_for() == 'default_catalog') }}
{%- endmacro %}

{# Internal-catalog relations omit the catalog; external catalogs are carried
   in Relation.database. Core v2 may use an empty string for an absent database. #}
-- funcsign: (optional[string]) -> optional[string]
{% macro starrocks__external_catalog(database) -%}
  {% if database is not none and database | string | length > 0 and database != 'default_catalog' %}
    {{ return(database) }}
  {% endif %}
  {{ return(none) }}
{%- endmacro %}
