-- Bidirectional Archetype matchup matrix for Eligible Tournaments (ADR-0004).
-- Grain: (format_era_id, tournament_tier, archetype_id, opponent_archetype_id).
-- Additive counts (wins, losses, draws, decisive_matches, mirror_matches, total_matches)
-- allow exact re-aggregation across Format Eras or tournament tiers in AnalysisEngine.
{% set prior_strength = var('matchup_prior_strength', 6.0) | float %}
{% set wilson_z = 1.959963984540054 %}
{% set wilson_z2 = 3.841458820694124 %}

with eligible_classified_matches as (
    select
        match_id,
        format_era_id,
        tournament_tier,
        archetype_id,
        archetype_name,
        opponent_archetype_id,
        opponent_archetype_name,
        is_win,
        is_loss,
        is_draw,
        is_mirror
    from {{ ref('fct_matches') }}
    where
        is_eligible
        and archetype_id != 'unclassified'
        and opponent_archetype_id != 'unclassified'
),

non_mirror_agg as (
    select
        format_era_id,
        tournament_tier,
        archetype_id,
        max(archetype_name) as archetype_name,
        opponent_archetype_id,
        max(opponent_archetype_name) as opponent_archetype_name,
        false as is_mirror,
        cast(sum(case when is_win then 1 else 0 end) as integer) as wins,
        cast(sum(case when is_loss then 1 else 0 end) as integer) as losses,
        cast(sum(case when is_draw then 1 else 0 end) as integer) as draws,
        cast(sum(case when is_win or is_loss then 1 else 0 end) as integer) as decisive_matches,
        cast(0 as integer) as mirror_matches,
        cast(count(*) as integer) as total_matches
    from eligible_classified_matches
    where not is_mirror
    group by
        format_era_id,
        tournament_tier,
        archetype_id,
        opponent_archetype_id
),

slice_archetypes as (
    select
        format_era_id,
        tournament_tier,
        archetype_id,
        max(archetype_name) as archetype_name
    from eligible_classified_matches
    group by
        format_era_id,
        tournament_tier,
        archetype_id
),

mirror_counts as (
    select
        format_era_id,
        tournament_tier,
        archetype_id,
        cast(count(distinct match_id) as integer) as mirror_matches,
        cast(count(distinct case when is_draw then match_id end) as integer) as draws
    from eligible_classified_matches
    where is_mirror
    group by
        format_era_id,
        tournament_tier,
        archetype_id
),

mirror_agg as (
    select
        sa.format_era_id,
        sa.tournament_tier,
        sa.archetype_id,
        sa.archetype_name,
        sa.archetype_id as opponent_archetype_id,
        sa.archetype_name as opponent_archetype_name,
        true as is_mirror,
        cast(0 as integer) as wins,
        cast(0 as integer) as losses,
        coalesce(mc.draws, 0) as draws,
        cast(0 as integer) as decisive_matches,
        coalesce(mc.mirror_matches, 0) as mirror_matches,
        coalesce(mc.mirror_matches, 0) as total_matches
    from slice_archetypes as sa
    left join mirror_counts as mc
        on sa.format_era_id is not distinct from mc.format_era_id
        and sa.tournament_tier = mc.tournament_tier
        and sa.archetype_id = mc.archetype_id
),

unioned as (
    select * from non_mirror_agg
    union all
    select * from mirror_agg
),

with_raw as (
    select
        u.*,
        e.era_name,
        cast({{ prior_strength }} as double) as prior_strength,
        case
            when u.is_mirror then 0.5
            when u.decisive_matches > 0
                then cast(u.wins as double) / u.decisive_matches
            else null
        end as raw_win_rate
    from unioned as u
    left join {{ ref('dim_format_era') }} as e
        on u.format_era_id = e.format_era_id
),

with_wilson as (
    select
        *,
        case
            when not is_mirror and decisive_matches > 0 then
                (raw_win_rate + ({{ wilson_z2 }} / (2.0 * decisive_matches)))
                / (1.0 + ({{ wilson_z2 }} / decisive_matches))
            else null
        end as wilson_center,
        case
            when not is_mirror and decisive_matches > 0 then
                (
                    {{ wilson_z }} * sqrt(
                        (
                            raw_win_rate * (1.0 - raw_win_rate)
                            + ({{ wilson_z2 }} / (4.0 * decisive_matches))
                        ) / decisive_matches
                    )
                ) / (1.0 + ({{ wilson_z2 }} / decisive_matches))
            else null
        end as wilson_half
    from with_raw
)

select
    coalesce(format_era_id, 'unknown')
        || '|' || tournament_tier
        || '|' || archetype_id
        || '|' || opponent_archetype_id as matchup_id,
    format_era_id,
    era_name,
    tournament_tier,
    archetype_id,
    archetype_name,
    opponent_archetype_id,
    opponent_archetype_name,
    is_mirror,
    wins,
    losses,
    draws,
    decisive_matches,
    mirror_matches,
    total_matches,
    prior_strength,
    raw_win_rate,
    case
        when is_mirror then 0.5
        else (cast(wins as double) + 0.5 * prior_strength)
            / (cast(decisive_matches as double) + prior_strength)
    end as calibrated_win_rate,
    case
        when is_mirror then 0.5
        when decisive_matches = 0 then 0.0
        else greatest(0.0, wilson_center - wilson_half)
    end as ci_lower,
    case
        when is_mirror then 0.5
        when decisive_matches = 0 then 1.0
        else least(1.0, wilson_center + wilson_half)
    end as ci_upper,
    case
        when total_matches > 0 then cast(draws as double) / total_matches
        else null
    end as draw_rate
from with_wilson
order by
    format_era_id asc nulls last,
    tournament_tier asc,
    archetype_id asc,
    opponent_archetype_id asc
