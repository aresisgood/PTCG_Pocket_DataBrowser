-- Ensure Card-aligned fct_entry_cards preserves exact total card counts per Submitted Decklist.
with source_totals as (
    select
        ec.entry_id,
        sum(ec.card_count) as expected_total_cards
    from {{ ref('stg_entry_cards') }} as ec
    inner join {{ ref('fct_entries') }} as e
        on ec.entry_id = e.entry_id
    group by ec.entry_id
),

fact_totals as (
    select
        entry_id,
        sum(card_count) as actual_total_cards,
        min(card_count) as min_card_count
    from {{ ref('fct_entry_cards') }}
    group by entry_id
)

select
    coalesce(s.entry_id, f.entry_id) as entry_id
from source_totals as s
full outer join fact_totals as f
    on s.entry_id = f.entry_id
where
    s.entry_id is null
    or f.entry_id is null
    or s.expected_total_cards != f.actual_total_cards
    or f.min_card_count < 1
