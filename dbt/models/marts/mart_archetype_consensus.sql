-- Consensus Decklist aggregated across all Eligible Tournament Submitted Decklists
-- per Format Era and Archetype, aligned to deduplicated functional Card granularity.
with eligible_entries as (
    select * from {{ ref('int_eligible_decklist_entries') }}
),

archetype_totals as (
    select
        format_era_id,
        max(era_name) as era_name,
        archetype_id,
        max(archetype_name) as archetype_name,
        cast(count(*) as integer) as archetype_entries
    from eligible_entries
    group by
        format_era_id,
        archetype_id
),

card_usage as (
    select
        e.format_era_id,
        e.archetype_id,
        ec.card_id,
        cast(count(*) as integer) as entries_with_card,
        cast(sum(ec.card_count) as integer) as total_copies
    from eligible_entries as e
    inner join {{ ref('fct_entry_cards') }} as ec
        on e.entry_id = ec.entry_id
    where ec.card_id is not null
    group by
        e.format_era_id,
        e.archetype_id,
        ec.card_id
),

scored as (
    select
        coalesce(cu.format_era_id, 'unknown')
            || '|' || cu.archetype_id
            || '|' || cu.card_id as archetype_consensus_id,
        cu.format_era_id,
        totals.era_name,
        cu.archetype_id,
        totals.archetype_name,
        cu.card_id,
        c.card_name,
        c.card_type,
        coalesce(c.trainer_type, '') as trainer_type,
        coalesce(c.element, '') as element,
        c.canonical_print_id,
        coalesce(c.canonical_image_url, '') as canonical_image_url,
        totals.archetype_entries,
        cu.entries_with_card,
        cu.total_copies,
        cast(cu.entries_with_card as double) / totals.archetype_entries as adoption_rate,
        cast(cu.total_copies as double) / cu.entries_with_card as avg_copies_when_included,
        cast(cu.total_copies as double) / totals.archetype_entries as avg_copies_overall
    from card_usage as cu
    inner join archetype_totals as totals
        on cu.format_era_id is not distinct from totals.format_era_id
        and cu.archetype_id = totals.archetype_id
    inner join {{ ref('dim_card') }} as c
        on cu.card_id = c.card_id
)

select
    archetype_consensus_id,
    format_era_id,
    era_name,
    archetype_id,
    archetype_name,
    card_id,
    card_name,
    card_type,
    trainer_type,
    element,
    canonical_print_id,
    canonical_image_url,
    archetype_entries,
    entries_with_card,
    total_copies,
    adoption_rate,
    avg_copies_when_included,
    avg_copies_overall,
    case
        when adoption_rate >= 0.8 then 'core'
        when adoption_rate >= 0.25 then 'flex'
        else 'tech'
    end as card_role
from scored
order by
    format_era_id asc nulls last,
    archetype_id asc,
    adoption_rate desc,
    avg_copies_when_included desc,
    card_name asc
