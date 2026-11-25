{# Adapter data type translations. Native type operations belong in the
   Core v2 Rust adapter; these macros preserve the v1 Jinja dispatch surface. #}

-- funcsign: () -> string
{% macro starrocks__type_string() %}{{ return(api.Column.translate_type('string')) }}{% endmacro %}

-- funcsign: () -> string
{% macro starrocks__type_timestamp() %}{{ return(api.Column.translate_type('datetime')) }}{% endmacro %}

-- funcsign: () -> string
{% macro starrocks__type_float() %}{{ return(api.Column.translate_type('float')) }}{% endmacro %}

-- funcsign: () -> string
{% macro starrocks__type_numeric() %}{{ return(api.Column.numeric_type('decimal', 28, 6)) }}{% endmacro %}

-- funcsign: () -> string
{% macro starrocks__type_bigint() %}{{ return(api.Column.translate_type('bigint')) }}{% endmacro %}

-- funcsign: () -> string
{% macro starrocks__type_int() %}{{ return(api.Column.translate_type('int')) }}{% endmacro %}

-- funcsign: () -> string
{% macro starrocks__type_boolean() %}{{ return(api.Column.translate_type('boolean')) }}{% endmacro %}
