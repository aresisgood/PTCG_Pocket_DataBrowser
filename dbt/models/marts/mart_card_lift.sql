-- Tech Card Win-Rate Lift & Top Cut Rate Lift within each Format Era and Archetype.
-- Compares entries including a functional Card vs entries excluding it, reporting
-- both groups' sample counts, Wilson 95% CIs, Newcombe-Wilson 95% difference CIs,
-- and Empirical Bayes (Beta-Binomial) shrunk lift.
{% set prior_strength = var('eb_prior_strength', 20.0) %}

with eligible_entries as (
    select * from {{ ref('int_eligible_decklist_entries') }}
),

entry_match_stats as (
    select
        entry_id,
        cast(sum(case when not is_mirror and is_win then 1 else 0 end) as integer)
            as non_mirror_wins,
        cast(sum(case when not is_mirror and is_loss then 1 else 0 end) as integer)
            as non_mirror_losses
    from {{ ref('fct_matches') }}
    where is_eligible
    group by entry_id
),

entry_enriched as (
    select
        e.entry_id,
        e.format_era_id,
        e.era_name,
        e.archetype_id,
        e.archetype_name,
        e.made_top_cut,
        e.has_top_cut,
        coalesce(m.non_mirror_wins, 0) as non_mirror_wins,
        coalesce(m.non_mirror_losses, 0) as non_mirror_losses
    from eligible_entries as e
    left join entry_match_stats as m
        on e.entry_id = m.entry_id
),

archetype_totals as (
    select
        format_era_id,
        archetype_id,
        cast(count(*) as integer) as arch_entries,
        cast(sum(non_mirror_wins) as integer) as arch_nm_wins,
        cast(sum(non_mirror_losses) as integer) as arch_nm_losses,
        cast(sum(case when has_top_cut then 1 else 0 end) as integer)
            as arch_top_cut_field_entries,
        cast(sum(case when has_top_cut and made_top_cut then 1 else 0 end) as integer)
            as arch_top_cut_entries
    from entry_enriched
    group by
        format_era_id,
        archetype_id
),

with_card_stats as (
    select
        e.format_era_id,
        e.archetype_id,
        ec.card_id,
        cast(count(*) as integer) as with_entries,
        cast(sum(e.non_mirror_wins) as integer) as with_non_mirror_wins,
        cast(sum(e.non_mirror_losses) as integer) as with_non_mirror_losses,
        cast(sum(case when e.has_top_cut then 1 else 0 end) as integer)
            as with_top_cut_field_entries,
        cast(sum(case when e.has_top_cut and e.made_top_cut then 1 else 0 end) as integer)
            as with_top_cut_entries
    from entry_enriched as e
    inner join {{ ref('fct_entry_cards') }} as ec
        on e.entry_id = ec.entry_id
    where ec.card_id is not null
    group by
        e.format_era_id,
        e.archetype_id,
        ec.card_id
),

group_counts as (
    select
        c.archetype_consensus_id as card_lift_id,
        c.format_era_id,
        c.era_name,
        c.archetype_id,
        c.archetype_name,
        c.card_id,
        c.card_name,
        c.card_type,
        c.canonical_print_id,
        c.archetype_entries,
        c.adoption_rate,
        c.avg_copies_when_included,
        w.with_entries,
        (totals.arch_entries - w.with_entries) as without_entries,
        w.with_non_mirror_wins,
        w.with_non_mirror_losses,
        (w.with_non_mirror_wins + w.with_non_mirror_losses)
            as with_non_mirror_decisive_matches,
        (totals.arch_nm_wins - w.with_non_mirror_wins) as without_non_mirror_wins,
        (totals.arch_nm_losses - w.with_non_mirror_losses) as without_non_mirror_losses,
        (
            (totals.arch_nm_wins - w.with_non_mirror_wins)
            + (totals.arch_nm_losses - w.with_non_mirror_losses)
        ) as without_non_mirror_decisive_matches,
        case
            when (totals.arch_nm_wins + totals.arch_nm_losses) > 0
                then cast(totals.arch_nm_wins as double)
                    / (totals.arch_nm_wins + totals.arch_nm_losses)
            else 0.5
        end as baseline_win_rate,
        w.with_top_cut_field_entries,
        w.with_top_cut_entries,
        (totals.arch_top_cut_field_entries - w.with_top_cut_field_entries)
            as without_top_cut_field_entries,
        (totals.arch_top_cut_entries - w.with_top_cut_entries)
            as without_top_cut_entries
    from {{ ref('mart_archetype_consensus') }} as c
    inner join archetype_totals as totals
        on c.format_era_id is not distinct from totals.format_era_id
        and c.archetype_id = totals.archetype_id
    inner join with_card_stats as w
        on c.format_era_id is not distinct from w.format_era_id
        and c.archetype_id = w.archetype_id
        and c.card_id = w.card_id
    where
        w.with_entries > 0
        and (totals.arch_entries - w.with_entries) > 0
),

rates_and_wilson as (
    select
        *,
        case
            when with_non_mirror_decisive_matches > 0
                then cast(with_non_mirror_wins as double) / with_non_mirror_decisive_matches
            else null
        end as with_non_mirror_win_rate,
        {{ wilson_ci_lower('with_non_mirror_wins', 'with_non_mirror_decisive_matches') }}
            as with_win_rate_ci_lower,
        {{ wilson_ci_upper('with_non_mirror_wins', 'with_non_mirror_decisive_matches') }}
            as with_win_rate_ci_upper,
        case
            when without_non_mirror_decisive_matches > 0
                then cast(without_non_mirror_wins as double)
                    / without_non_mirror_decisive_matches
            else null
        end as without_non_mirror_win_rate,
        {{ wilson_ci_lower('without_non_mirror_wins', 'without_non_mirror_decisive_matches') }}
            as without_win_rate_ci_lower,
        {{ wilson_ci_upper('without_non_mirror_wins', 'without_non_mirror_decisive_matches') }}
            as without_win_rate_ci_upper,
        case
            when with_top_cut_field_entries > 0
                then cast(with_top_cut_entries as double) / with_top_cut_field_entries
            else null
        end as with_top_cut_rate,
        {{ wilson_ci_lower('with_top_cut_entries', 'with_top_cut_field_entries') }}
            as with_top_cut_ci_lower,
        {{ wilson_ci_upper('with_top_cut_entries', 'with_top_cut_field_entries') }}
            as with_top_cut_ci_upper,
        case
            when without_top_cut_field_entries > 0
                then cast(without_top_cut_entries as double) / without_top_cut_field_entries
            else null
        end as without_top_cut_rate,
        {{ wilson_ci_lower('without_top_cut_entries', 'without_top_cut_field_entries') }}
            as without_top_cut_ci_lower,
        {{ wilson_ci_upper('without_top_cut_entries', 'without_top_cut_field_entries') }}
            as without_top_cut_ci_upper
    from group_counts
),

lifts as (
    select
        card_lift_id,
        format_era_id,
        era_name,
        archetype_id,
        archetype_name,
        card_id,
        card_name,
        card_type,
        canonical_print_id,
        archetype_entries,
        adoption_rate,
        avg_copies_when_included,
        with_entries,
        without_entries,
        with_non_mirror_wins,
        with_non_mirror_losses,
        with_non_mirror_decisive_matches,
        without_non_mirror_wins,
        without_non_mirror_losses,
        without_non_mirror_decisive_matches,
        with_non_mirror_win_rate,
        with_win_rate_ci_lower,
        with_win_rate_ci_upper,
        without_non_mirror_win_rate,
        without_win_rate_ci_lower,
        without_win_rate_ci_upper,
        case
            when with_non_mirror_win_rate is not null
                and without_non_mirror_win_rate is not null
                then with_non_mirror_win_rate - without_non_mirror_win_rate
            else null
        end as win_rate_lift,
        {{ newcombe_wilson_diff_lower(
            'with_non_mirror_win_rate',
            'with_win_rate_ci_lower',
            'without_non_mirror_win_rate',
            'without_win_rate_ci_upper'
        ) }} as win_rate_lift_ci_lower,
        {{ newcombe_wilson_diff_upper(
            'with_non_mirror_win_rate',
            'with_win_rate_ci_upper',
            'without_non_mirror_win_rate',
            'without_win_rate_ci_lower'
        ) }} as win_rate_lift_ci_upper,
        case
            when with_non_mirror_decisive_matches > 0
                and without_non_mirror_decisive_matches > 0
                then (
                    (cast(with_non_mirror_wins as double) + ({{ prior_strength }} * baseline_win_rate))
                    / (with_non_mirror_decisive_matches + {{ prior_strength }})
                ) - (
                    (cast(without_non_mirror_wins as double) + ({{ prior_strength }} * baseline_win_rate))
                    / (without_non_mirror_decisive_matches + {{ prior_strength }})
                )
            else null
        end as eb_win_rate_lift,
        with_top_cut_field_entries,
        with_top_cut_entries,
        without_top_cut_field_entries,
        without_top_cut_entries,
        with_top_cut_rate,
        without_top_cut_rate,
        case
            when with_top_cut_rate is not null
                and without_top_cut_rate is not null
                then with_top_cut_rate - without_top_cut_rate
            else null
        end as top_cut_rate_lift,
        {{ newcombe_wilson_diff_lower(
            'with_top_cut_rate',
            'with_top_cut_ci_lower',
            'without_top_cut_rate',
            'without_top_cut_ci_upper'
        ) }} as top_cut_lift_ci_lower,
        {{ newcombe_wilson_diff_upper(
            'with_top_cut_rate',
            'with_top_cut_ci_upper',
            'without_top_cut_rate',
            'without_top_cut_ci_lower'
        ) }} as top_cut_lift_ci_upper
    from rates_and_wilson
)

select
    card_lift_id,
    format_era_id,
    era_name,
    archetype_id,
    archetype_name,
    card_id,
    card_name,
    card_type,
    canonical_print_id,
    archetype_entries,
    adoption_rate,
    avg_copies_when_included,
    with_entries,
    without_entries,
    with_non_mirror_wins,
    with_non_mirror_losses,
    with_non_mirror_decisive_matches,
    without_non_mirror_wins,
    without_non_mirror_losses,
    without_non_mirror_decisive_matches,
    with_non_mirror_win_rate,
    with_win_rate_ci_lower,
    with_win_rate_ci_upper,
    without_non_mirror_win_rate,
    without_win_rate_ci_lower,
    without_win_rate_ci_upper,
    win_rate_lift,
    win_rate_lift_ci_lower,
    win_rate_lift_ci_upper,
    eb_win_rate_lift,
    coalesce(
        win_rate_lift_ci_lower > 0.0 or win_rate_lift_ci_upper < 0.0,
        false
    ) as is_win_rate_lift_significant,
    with_top_cut_field_entries,
    with_top_cut_entries,
    without_top_cut_field_entries,
    without_top_cut_entries,
    with_top_cut_rate,
    without_top_cut_rate,
    top_cut_rate_lift,
    top_cut_lift_ci_lower,
    top_cut_lift_ci_upper,
    coalesce(
        top_cut_lift_ci_lower > 0.0 or top_cut_lift_ci_upper < 0.0,
        false
    ) as is_top_cut_lift_significant
from lifts
order by
    format_era_id asc nulls last,
    archetype_id asc,
    eb_win_rate_lift desc nulls last,
    win_rate_lift desc nulls last,
    card_name asc
