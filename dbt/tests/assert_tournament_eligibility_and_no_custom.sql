-- Ensure non-standard (e.g. CUSTOM) tournaments never enter Gold tables
-- and tournament_tier / is_eligible thresholds match domain rules strictly.
with non_standard_source_ids as (
    select tournament_id
    from {{ ref('stg_tournaments') }}
    where raw_format is not null and raw_format != 'STANDARD'
),

tier_or_eligibility_violations as (
    select
        tournament_id,
        'tier_or_eligibility_mismatch' as violation_type
    from {{ ref('dim_tournament') }}
    where
        format != 'STANDARD'
        or players < 0
        or (players >= 128 and (tournament_tier != 'Major' or not is_eligible))
        or (players >= 50 and players < 128 and (tournament_tier != 'Standard' or not is_eligible))
        or (players < 50 and (tournament_tier != 'Small' or is_eligible))
),

leaked_non_standard as (
    select tournament_id, 'dim_tournament_custom_leak' as violation_type
    from {{ ref('dim_tournament') }}
    where tournament_id in (select tournament_id from non_standard_source_ids)
    union all
    select tournament_id, 'fct_entries_custom_leak' as violation_type
    from {{ ref('fct_entries') }}
    where tournament_id in (select tournament_id from non_standard_source_ids)
    union all
    select tournament_id, 'fct_entry_cards_custom_leak' as violation_type
    from {{ ref('fct_entry_cards') }}
    where tournament_id in (select tournament_id from non_standard_source_ids)
    union all
    select tournament_id, 'fct_matches_custom_leak' as violation_type
    from {{ ref('fct_matches') }}
    where tournament_id in (select tournament_id from non_standard_source_ids)
)

select * from tier_or_eligibility_violations
union all
select * from leaked_non_standard
