-- Ensure mart_meta_summary metrics stay strictly within [0, 1] and counts reconcile.
with row_violations as (
    select
        meta_summary_id,
        'metric_bounds_or_reconciliation_error' as violation_type
    from {{ ref('mart_meta_summary') }}
    where
        entries < 1
        or swiss_entries < 0
        or swiss_entries > entries
        or top_cut_field_entries < 0
        or top_cut_field_entries > entries
        or slice_total_entries < entries
        or top_cut_entries < 0
        or top_cut_entries > top_cut_field_entries
        or meta_share < 0.0
        or meta_share > 1.0
        or (top_cut_field_entries = 0 and top_cut_rate is not null)
        or (
            top_cut_field_entries > 0
            and (top_cut_rate is null or top_cut_rate < 0.0 or top_cut_rate > 1.0)
        )
        or total_matches < 0
        or mirror_matches < 0
        or draws < 0
        or non_mirror_wins < 0
        or non_mirror_losses < 0
        or non_mirror_draws < 0
        or non_mirror_decisive_matches != (non_mirror_wins + non_mirror_losses)
        or (mirror_matches + non_mirror_decisive_matches + non_mirror_draws) != total_matches
        or (non_mirror_decisive_matches = 0 and non_mirror_win_rate is not null)
        or (
            non_mirror_decisive_matches > 0
            and (
                non_mirror_win_rate is null
                or non_mirror_win_rate < 0.0
                or non_mirror_win_rate > 1.0
            )
        )
        or (total_matches = 0 and draw_rate is not null)
        or (
            total_matches > 0
            and (draw_rate is null or draw_rate < 0.0 or draw_rate > 1.0)
        )
),

share_sum_violations as (
    select
        coalesce(format_era_id, 'unknown')
            || '|' || tournament_tier
            || '|' || cast(tournament_date as varchar) as meta_summary_id,
        'meta_share_sum_not_one' as violation_type
    from {{ ref('mart_meta_summary') }}
    group by
        format_era_id,
        tournament_tier,
        tournament_date
    having abs(sum(meta_share) - 1.0) > 1e-9
)

select * from row_violations
union all
select * from share_sum_violations
