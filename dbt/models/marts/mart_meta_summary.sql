-- Eligible Tournament (Standard 50-127 / Major >=128) daily & weekly Meta summary mart.
-- All numerator/denominator counts are strictly additive across Format Era, tier, date, and phase.
with eligible_entries as (
    select
        e.format_era_id,
        t.era_name,
        e.tournament_tier,
        e.tournament_date,
        e.tournament_week,
        e.archetype_id,
        e.archetype_name,
        e.made_top_cut,
        t.has_swiss,
        t.has_top_cut
    from {{ ref('fct_entries') }} as e
    inner join {{ ref('dim_tournament') }} as t
        on e.tournament_id = t.tournament_id
    where t.is_eligible
),

entry_agg as (
    select
        format_era_id,
        max(era_name) as era_name,
        tournament_tier,
        tournament_date,
        tournament_week,
        archetype_id,
        max(archetype_name) as archetype_name,
        cast(count(*) as integer) as entries,
        cast(sum(case when has_swiss then 1 else 0 end) as integer) as swiss_entries,
        cast(sum(case when has_top_cut then 1 else 0 end) as integer) as top_cut_field_entries,
        cast(sum(case when made_top_cut then 1 else 0 end) as integer) as top_cut_entries
    from eligible_entries
    group by
        format_era_id,
        tournament_tier,
        tournament_date,
        tournament_week,
        archetype_id
),

slice_totals as (
    select
        format_era_id,
        tournament_tier,
        tournament_date,
        cast(sum(entries) as integer) as slice_total_entries
    from entry_agg
    group by
        format_era_id,
        tournament_tier,
        tournament_date
),

match_agg as (
    select
        format_era_id,
        tournament_tier,
        tournament_date,
        archetype_id,
        cast(count(*) as integer) as total_matches,
        cast(sum(case when is_mirror then 1 else 0 end) as integer) as mirror_matches,
        cast(sum(case when is_draw then 1 else 0 end) as integer) as draws,
        cast(sum(case when not is_mirror and is_win then 1 else 0 end) as integer) as non_mirror_wins,
        cast(sum(case when not is_mirror and is_loss then 1 else 0 end) as integer) as non_mirror_losses,
        cast(sum(case when not is_mirror and is_draw then 1 else 0 end) as integer) as non_mirror_draws,
        cast(sum(case when phase = 'swiss' then 1 else 0 end) as integer) as swiss_matches,
        cast(sum(case when phase = 'swiss' and is_mirror then 1 else 0 end) as integer) as swiss_mirror_matches,
        cast(sum(case when phase = 'swiss' and not is_mirror and is_win then 1 else 0 end) as integer) as swiss_non_mirror_wins,
        cast(sum(case when phase = 'swiss' and not is_mirror and is_loss then 1 else 0 end) as integer) as swiss_non_mirror_losses,
        cast(sum(case when phase = 'swiss' and is_draw then 1 else 0 end) as integer) as swiss_draws,
        cast(sum(case when phase = 'top_cut' then 1 else 0 end) as integer) as top_cut_matches,
        cast(sum(case when phase = 'top_cut' and is_mirror then 1 else 0 end) as integer) as top_cut_mirror_matches,
        cast(sum(case when phase = 'top_cut' and not is_mirror and is_win then 1 else 0 end) as integer) as top_cut_non_mirror_wins,
        cast(sum(case when phase = 'top_cut' and not is_mirror and is_loss then 1 else 0 end) as integer) as top_cut_non_mirror_losses,
        cast(sum(case when phase = 'top_cut' and is_draw then 1 else 0 end) as integer) as top_cut_draws
    from {{ ref('fct_matches') }}
    where is_eligible
    group by
        format_era_id,
        tournament_tier,
        tournament_date,
        archetype_id
),

combined as (
    select
        coalesce(ea.format_era_id, 'unknown')
            || '|' || ea.tournament_tier
            || '|' || cast(ea.tournament_date as varchar)
            || '|' || ea.archetype_id as meta_summary_id,
        ea.format_era_id,
        ea.era_name,
        ea.tournament_tier,
        ea.tournament_date,
        ea.tournament_week,
        ea.archetype_id,
        ea.archetype_name,
        ea.entries,
        ea.swiss_entries,
        ea.top_cut_field_entries,
        st.slice_total_entries,
        cast(ea.entries as double) / st.slice_total_entries as meta_share,
        ea.top_cut_entries,
        case
            when ea.top_cut_field_entries > 0
                then cast(ea.top_cut_entries as double) / ea.top_cut_field_entries
            else null
        end as top_cut_rate,
        coalesce(ma.total_matches, 0) as total_matches,
        coalesce(ma.mirror_matches, 0) as mirror_matches,
        coalesce(ma.draws, 0) as draws,
        coalesce(ma.non_mirror_wins, 0) as non_mirror_wins,
        coalesce(ma.non_mirror_losses, 0) as non_mirror_losses,
        coalesce(ma.non_mirror_draws, 0) as non_mirror_draws,
        coalesce(ma.non_mirror_wins, 0) + coalesce(ma.non_mirror_losses, 0) as non_mirror_decisive_matches,
        coalesce(ma.swiss_matches, 0) as swiss_matches,
        coalesce(ma.swiss_mirror_matches, 0) as swiss_mirror_matches,
        coalesce(ma.swiss_non_mirror_wins, 0) as swiss_non_mirror_wins,
        coalesce(ma.swiss_non_mirror_losses, 0) as swiss_non_mirror_losses,
        coalesce(ma.swiss_draws, 0) as swiss_draws,
        coalesce(ma.top_cut_matches, 0) as top_cut_matches,
        coalesce(ma.top_cut_mirror_matches, 0) as top_cut_mirror_matches,
        coalesce(ma.top_cut_non_mirror_wins, 0) as top_cut_non_mirror_wins,
        coalesce(ma.top_cut_non_mirror_losses, 0) as top_cut_non_mirror_losses,
        coalesce(ma.top_cut_draws, 0) as top_cut_draws
    from entry_agg as ea
    inner join slice_totals as st
        on ea.format_era_id is not distinct from st.format_era_id
        and ea.tournament_tier = st.tournament_tier
        and ea.tournament_date = st.tournament_date
    left join match_agg as ma
        on ea.format_era_id is not distinct from ma.format_era_id
        and ea.tournament_tier = ma.tournament_tier
        and ea.tournament_date = ma.tournament_date
        and ea.archetype_id = ma.archetype_id
)

select
    meta_summary_id,
    format_era_id,
    era_name,
    tournament_tier,
    tournament_date,
    tournament_week,
    archetype_id,
    archetype_name,
    entries,
    swiss_entries,
    top_cut_field_entries,
    slice_total_entries,
    meta_share,
    top_cut_entries,
    top_cut_rate,
    total_matches,
    mirror_matches,
    draws,
    non_mirror_wins,
    non_mirror_losses,
    non_mirror_draws,
    non_mirror_decisive_matches,
    case
        when non_mirror_decisive_matches > 0
            then cast(non_mirror_wins as double) / non_mirror_decisive_matches
        else null
    end as non_mirror_win_rate,
    case
        when total_matches > 0
            then cast(draws as double) / total_matches
        else null
    end as draw_rate,
    swiss_matches,
    swiss_mirror_matches,
    swiss_non_mirror_wins,
    swiss_non_mirror_losses,
    swiss_draws,
    top_cut_matches,
    top_cut_mirror_matches,
    top_cut_non_mirror_wins,
    top_cut_non_mirror_losses,
    top_cut_draws
from combined
order by tournament_date desc, tournament_tier asc, entries desc, archetype_id asc
