with prints as (
    select * from {{ ref('int_card_fingerprints') }}
),

card_agg as (
    select
        card_id,
        count(*) as print_count,
        min(set_release_date) as first_release_date
    from prints
    group by card_id
),

canonical as (
    select *
    from prints
    where is_canonical_print
)

select
    c.card_id,
    c.card_name,
    c.card_type,
    c.trainer_type,
    c.element,
    c.stage,
    c.evolves_from,
    c.hp,
    c.weakness,
    c.retreat_cost,
    c.ability_name,
    c.ability_text,
    c.attacks_json,
    c.attacks_text,
    c.effect,
    (c.card_type = 'pokemon' and lower(c.stage) = 'basic') as is_basic_pokemon,
    (c.card_type = 'pokemon' and c.card_name like '% ex') as is_ex,
    a.print_count,
    c.print_id as canonical_print_id,
    c.set_id as canonical_set_id,
    c.number as canonical_number,
    c.card_number_int as canonical_number_int,
    c.image_url as canonical_image_url,
    a.first_release_date
from canonical as c
inner join card_agg as a
    on c.card_id = a.card_id
order by
    a.first_release_date asc nulls last,
    c.set_id asc,
    c.card_number_int asc nulls last,
    c.number asc,
    c.card_id asc
