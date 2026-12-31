-- Ensure dim_card print counts and canonical print flags match dim_card_print exactly.
with actual_counts as (
    select
        card_id,
        count(*) as actual_print_count,
        sum(case when is_canonical_print then 1 else 0 end) as canonical_count
    from {{ ref('dim_card_print') }}
    group by card_id
)

select
    c.card_id,
    c.print_count,
    a.actual_print_count,
    a.canonical_count
from {{ ref('dim_card') }} as c
left join actual_counts as a
    on c.card_id = a.card_id
where
    a.card_id is null
    or c.print_count != a.actual_print_count
    or c.print_count < 1
    or a.canonical_count != 1
