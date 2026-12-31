-- Validate mart_matchups invariants:
-- 1. All probabilities and Wilson 95% CI bounds lie in [0, 1] with ci_lower <= estimate <= ci_upper.
-- 2. Empirical Bayes calibrated_win_rate strictly shrinks raw_win_rate toward 0.5 without overshooting.
-- 3. Non-mirror matchups are bidirectionally symmetric (wins/losses swap, rates & CIs complement to 1.0).
-- 4. Diagonal Mirror Match rows are fixed at 50% and never pollute non-mirror win/loss totals.
with row_violations as (
    select
        matchup_id,
        'row_bounds_or_mirror_invariant_error' as violation_type
    from {{ ref('mart_matchups') }}
    where
        archetype_id = 'unclassified'
        or opponent_archetype_id = 'unclassified'
        or is_mirror != (archetype_id = opponent_archetype_id)
        or wins < 0
        or losses < 0
        or draws < 0
        or decisive_matches < 0
        or mirror_matches < 0
        or total_matches < 0
        or prior_strength <= 0.0
        or calibrated_win_rate < 0.0
        or calibrated_win_rate > 1.0
        or ci_lower < 0.0
        or ci_lower > 1.0
        or ci_upper < 0.0
        or ci_upper > 1.0
        or ci_lower > calibrated_win_rate + 1e-12
        or calibrated_win_rate > ci_upper + 1e-12
        or (
            raw_win_rate is not null
            and (
                raw_win_rate < 0.0
                or raw_win_rate > 1.0
                or ci_lower > raw_win_rate + 1e-12
                or raw_win_rate > ci_upper + 1e-12
            )
        )
        or (total_matches = 0 and draw_rate is not null)
        or (
            total_matches > 0
            and (draw_rate is null or draw_rate < 0.0 or draw_rate > 1.0)
        )
        or (
            is_mirror
            and (
                wins != 0
                or losses != 0
                or decisive_matches != 0
                or mirror_matches != total_matches
                or abs(raw_win_rate - 0.5) > 1e-12
                or abs(calibrated_win_rate - 0.5) > 1e-12
                or abs(ci_lower - 0.5) > 1e-12
                or abs(ci_upper - 0.5) > 1e-12
            )
        )
        or (
            not is_mirror
            and (
                mirror_matches != 0
                or total_matches < 1
                or decisive_matches != (wins + losses)
                or total_matches != (wins + losses + draws)
                or (decisive_matches = 0 and raw_win_rate is not null)
                or (decisive_matches > 0 and raw_win_rate is null)
                or (
                    decisive_matches > 0
                    and abs(calibrated_win_rate - 0.5) > abs(raw_win_rate - 0.5) + 1e-12
                )
                or (
                    decisive_matches > 0
                    and raw_win_rate > 0.5
                    and (calibrated_win_rate < 0.5 - 1e-12 or calibrated_win_rate > raw_win_rate + 1e-12)
                )
                or (
                    decisive_matches > 0
                    and raw_win_rate < 0.5
                    and (calibrated_win_rate > 0.5 + 1e-12 or calibrated_win_rate < raw_win_rate - 1e-12)
                )
            )
        )
),

symmetry_violations as (
    select
        a.matchup_id,
        'bidirectional_symmetry_error' as violation_type
    from {{ ref('mart_matchups') }} as a
    left join {{ ref('mart_matchups') }} as b
        on a.format_era_id is not distinct from b.format_era_id
        and a.tournament_tier = b.tournament_tier
        and a.archetype_id = b.opponent_archetype_id
        and a.opponent_archetype_id = b.archetype_id
    where
        b.matchup_id is null
        or a.is_mirror != b.is_mirror
        or (
            not a.is_mirror
            and (
                a.wins != b.losses
                or a.losses != b.wins
                or a.draws != b.draws
                or a.decisive_matches != b.decisive_matches
                or a.total_matches != b.total_matches
                or abs(a.calibrated_win_rate + b.calibrated_win_rate - 1.0) > 1e-9
                or abs(a.ci_lower + b.ci_upper - 1.0) > 1e-9
                or abs(a.ci_upper + b.ci_lower - 1.0) > 1e-9
                or (
                    a.raw_win_rate is not null
                    and abs(a.raw_win_rate + b.raw_win_rate - 1.0) > 1e-9
                )
            )
        )
),

fct_reconcile as (
    select
        format_era_id,
        tournament_tier,
        archetype_id,
        cast(sum(case when not is_mirror and is_win then 1 else 0 end) as integer) as expected_wins,
        cast(sum(case when not is_mirror and is_loss then 1 else 0 end) as integer) as expected_losses,
        cast(count(distinct case when is_mirror then match_id end) as integer) as expected_mirrors
    from {{ ref('fct_matches') }}
    where
        is_eligible
        and archetype_id != 'unclassified'
        and opponent_archetype_id != 'unclassified'
    group by
        format_era_id,
        tournament_tier,
        archetype_id
),

mart_reconcile as (
    select
        format_era_id,
        tournament_tier,
        archetype_id,
        cast(sum(wins) as integer) as actual_wins,
        cast(sum(losses) as integer) as actual_losses,
        cast(sum(mirror_matches) as integer) as actual_mirrors
    from {{ ref('mart_matchups') }}
    group by
        format_era_id,
        tournament_tier,
        archetype_id
),

reconcile_violations as (
    select
        coalesce(f.format_era_id, m.format_era_id, 'unknown')
            || '|' || coalesce(f.tournament_tier, m.tournament_tier)
            || '|' || coalesce(f.archetype_id, m.archetype_id) as matchup_id,
        'non_mirror_or_mirror_reconciliation_error' as violation_type
    from fct_reconcile as f
    full outer join mart_reconcile as m
        on f.format_era_id is not distinct from m.format_era_id
        and f.tournament_tier = m.tournament_tier
        and f.archetype_id = m.archetype_id
    where
        f.archetype_id is null
        or m.archetype_id is null
        or f.expected_wins != m.actual_wins
        or f.expected_losses != m.actual_losses
        or f.expected_mirrors != m.actual_mirrors
)

select * from row_violations
union all
select * from symmetry_violations
union all
select * from reconcile_violations
