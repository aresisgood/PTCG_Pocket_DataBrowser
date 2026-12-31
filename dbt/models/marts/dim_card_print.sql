with prints as (
    select * from {{ ref('int_card_fingerprints') }}
),

eras as (
    select
        format_era_id,
        era_start_date
    from {{ ref('dim_format_era') }}
)

select
    p.print_id,
    p.card_id,
    p.card_name,
    p.url,
    p.set_id,
    p.set_name,
    p.set_release_date,
    p.set_card_count,
    e.format_era_id,
    p.number,
    p.card_number_int,
    p.rarity,
    p.pack,
    p.illustrator,
    p.image_url,
    p.is_canonical_print
from prints as p
left join eras as e
    on p.set_release_date = e.era_start_date
order by
    p.set_release_date asc nulls last,
    p.set_id asc,
    p.card_number_int asc nulls last,
    p.number asc
