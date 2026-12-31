-- Eligible single-deck Tournament Entries with valid catalog-matched Submitted Decklists.
-- Shared population for Consensus Decklist and Tech Card Win-Rate Lift marts.
with entry_card_quality as (
    select
        entry_id,
        min(card_count) as min_card_count,
        max(card_count) as max_card_count,
        sum(case when card_id is not null then 1 else 0 end) as matched_card_rows
    from {{ ref('fct_entry_cards') }}
    group by entry_id
)

select
    e.entry_id,
    e.tournament_id,
    e.player_id,
    e.format_era_id,
    t.era_name,
    e.archetype_id,
    e.archetype_name,
    e.made_top_cut,
    t.has_top_cut
from {{ ref('fct_entries') }} as e
inner join {{ ref('dim_tournament') }} as t
    on e.tournament_id = t.tournament_id
inner join entry_card_quality as q
    on e.entry_id = q.entry_id
where
    t.is_eligible
    and e.format_era_id is not null
    and e.has_decklist
    and not e.is_multi_deck
    and not e.is_unclassified
    and q.matched_card_rows > 0
    and q.min_card_count >= 1
    and q.max_card_count <= 2
