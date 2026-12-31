{% macro _wilson_ci(successes, trials, bound, z=1.959963984540054) %}
{% set op = '-' if bound == 'lower' else '+' %}
{% set clamp_fn = 'greatest' if bound == 'lower' else 'least' %}
{% set clamp_val = '0.0' if bound == 'lower' else '1.0' %}
case
    when ({{ trials }}) > 0 then {{ clamp_fn }}(
        {{ clamp_val }},
        (
            (cast(({{ successes }}) as double) / ({{ trials }}))
            + (({{ z }} * {{ z }}) / (2.0 * ({{ trials }})))
            {{ op }} ({{ z }} * sqrt(
                greatest(
                    0.0,
                    (
                        (cast(({{ successes }}) as double) / ({{ trials }}))
                        * (1.0 - (cast(({{ successes }}) as double) / ({{ trials }})))
                        / ({{ trials }})
                    )
                    + (({{ z }} * {{ z }}) / (4.0 * ({{ trials }}) * ({{ trials }})))
                )
            ))
        ) / (1.0 + (({{ z }} * {{ z }}) / ({{ trials }})))
    )
    else null
end
{% endmacro %}

{% macro wilson_ci_lower(successes, trials, z=1.959963984540054) %}
{{ _wilson_ci(successes, trials, 'lower', z) }}
{% endmacro %}

{% macro wilson_ci_upper(successes, trials, z=1.959963984540054) %}
{{ _wilson_ci(successes, trials, 'upper', z) }}
{% endmacro %}

{% macro newcombe_wilson_diff_lower(p1, l1, p2, u2) %}
case
    when ({{ p1 }}) is not null and ({{ p2 }}) is not null then greatest(
        -1.0,
        (({{ p1 }}) - ({{ p2 }}))
        - sqrt(
            power(({{ p1 }}) - ({{ l1 }}), 2)
            + power(({{ u2 }}) - ({{ p2 }}), 2)
        )
    )
    else null
end
{% endmacro %}

{% macro newcombe_wilson_diff_upper(p1, u1, p2, l2) %}
case
    when ({{ p1 }}) is not null and ({{ p2 }}) is not null then least(
        1.0,
        (({{ p1 }}) - ({{ p2 }}))
        + sqrt(
            power(({{ u1 }}) - ({{ p1 }}), 2)
            + power(({{ p2 }}) - ({{ l2 }}), 2)
        )
    )
    else null
end
{% endmacro %}
