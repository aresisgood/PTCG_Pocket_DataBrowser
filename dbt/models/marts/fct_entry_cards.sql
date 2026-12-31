-- Align Submitted Decklists to deduplicated functional Card granularity (dim_card),
-- summing counts across alternate-art or reprint Card Prints within the same entry.
with resolved_prints as (
    select
        ec.entry_id,
        ec.tournament_id,
        ec.player_id,
        e.format_era_id,
        e.archetype_id,
        p.card_id,
        coalesce(p.card_id, 'unmatched:' || ec.print_id) as card_key,
        coalesce(c.card_name, ec.card_name) as card_name,
        coalesce(c.card_type, ec.card_category) as card_category,
        ec.print_id,
        ec.card_count,
        (p.card_id is not null) as is_catalog_matched
    from {{ ref('stg_entry_cards') }} as ec
    inner join {{ ref('fct_entries') }} as e
        on ec.entry_id = e.entry_id
    left join {{ ref('dim_card_print') }} as p
        on ec.print_id = p.print_id
    left join {{ ref('dim_card') }} as c
        on p.card_id = c.card_id
)

select
    entry_id || ':' || card_key as entry_card_id,
    entry_id,
    tournament_id,
    player_id,
    format_era_id,
    archetype_id,
    card_id,
    max(card_name) as card_name,
    min(card_category) as card_category,
    cast(sum(card_count) as integer) as card_count,
    string_agg(distinct print_id, ',' order by print_id asc) as print_ids,
    bool_and(is_catalog_matched) as is_catalog_matched
from resolved_prints
group by
    entry_id,
    tournament_id,
    player_id,
    format_era_id,
    archetype_id,
    card_id,
    card_key
order by tournament_id asc, player_id asc, card_key asc
