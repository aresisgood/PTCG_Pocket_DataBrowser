with raw_entries as (
    select * from {{ source('bronze', 'entries') }}
)

select
    trim(tournament_id) || ':' || trim(player_id) as entry_id,
    trim(tournament_id) as tournament_id,
    trim(player_id) as player_id,
    nullif(trim(player_name), '') as player_name,
    nullif(trim(country), '') as country,
    cast("placing" as integer) as "placing",
    cast(wins as integer) as wins,
    cast(losses as integer) as losses,
    cast(ties as integer) as ties,
    cast(drop_round as integer) as drop_round,
    coalesce(nullif(trim(archetype_id), ''), 'unclassified') as archetype_id,
    case
        when nullif(trim(archetype_id), '') is null then 'Unclassified'
        else coalesce(nullif(trim(archetype_name), ''), trim(archetype_id))
    end as archetype_name,
    (nullif(trim(archetype_id), '') is null) as is_unclassified,
    cast(has_decklist as boolean) as has_decklist,
    cast(decklist_card_count as integer) as decklist_card_count,
    cast(is_multi_deck as boolean) as is_multi_deck,
    trim(year_month) as year_month
from raw_entries
qualify row_number() over (
    partition by trim(tournament_id), trim(player_id)
    order by cast("placing" as integer) asc nulls last
) = 1
