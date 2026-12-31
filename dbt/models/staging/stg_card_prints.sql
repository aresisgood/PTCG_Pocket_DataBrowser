with raw_cards as (
    select * from {{ source('bronze', 'cards') }}
)

select
    trim(set_id) || '-' || trim(number) as print_id,
    trim(url) as url,
    trim(set_id) as set_id,
    trim(number) as number,
    try_cast(trim(number) as integer) as card_number_int,
    trim(name) as card_name,
    lower(trim(card_type)) as card_type,
    coalesce(trim(trainer_type), '') as trainer_type,
    coalesce(trim(element), '') as element,
    coalesce(trim(stage), '') as stage,
    coalesce(trim(evolves_from), '') as evolves_from,
    cast(hp as integer) as hp,
    coalesce(trim(weakness), '') as weakness,
    coalesce(cast(retreat_cost as integer), 0) as retreat_cost,
    coalesce(trim(ability_name), '') as ability_name,
    coalesce(trim(ability_text), '') as ability_text,
    coalesce(trim(attacks_json), '[]') as attacks_json,
    coalesce(
        array_to_string(
            list_transform(
                from_json(
                    coalesce(trim(attacks_json), '[]'),
                    '[{"name":"VARCHAR","damage":"VARCHAR","effect":"VARCHAR"}]'
                ),
                x -> concat_ws(
                    ' ',
                    nullif(x.name, ''),
                    nullif(x.damage, ''),
                    nullif(x.effect, '')
                )
            ),
            ' '
        ),
        ''
    ) as attacks_text,
    coalesce(trim(effect), '') as effect,
    coalesce(trim(rarity), '') as rarity,
    coalesce(trim(pack), '') as pack,
    coalesce(trim(illustrator), '') as illustrator,
    coalesce(trim(set_name), '') as set_name,
    try_cast(nullif(trim(cast(set_release_date as varchar)), '') as date) as set_release_date,
    cast(set_card_count as integer) as set_card_count,
    coalesce(trim(image_url), '') as image_url
from raw_cards
