with raw_entry_cards as (
    select * from {{ source('bronze', 'entry_cards') }}
)

select
    trim(tournament_id) || ':' || trim(player_id) as entry_id,
    trim(tournament_id) as tournament_id,
    trim(player_id) as player_id,
    lower(trim(card_category)) as card_category,
    trim(set_code) as set_id,
    trim(card_number) as number,
    trim(set_code) || '-' || trim(card_number) as print_id,
    trim(card_name) as card_name,
    cast(count as integer) as card_count,
    trim(year_month) as year_month
from raw_entry_cards
qualify row_number() over (
    partition by
        trim(tournament_id),
        trim(player_id),
        lower(trim(card_category)),
        trim(set_code),
        trim(card_number)
    order by trim(year_month) desc
) = 1
