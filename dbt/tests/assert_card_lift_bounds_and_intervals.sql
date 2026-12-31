-- Ensure mart_card_lift sample counts, win-rate/Top-Cut lifts, and 95% CIs satisfy strict bounds.
select
    card_lift_id
from {{ ref('mart_card_lift') }}
where
    with_entries < 1
    or without_entries < 1
    or (with_entries + without_entries) != archetype_entries
    or adoption_rate <= 0.0
    or adoption_rate >= 1.0
    or avg_copies_when_included <= 0.0
    or avg_copies_when_included > 2.0
    or with_non_mirror_wins < 0
    or with_non_mirror_losses < 0
    or with_non_mirror_decisive_matches != (with_non_mirror_wins + with_non_mirror_losses)
    or without_non_mirror_wins < 0
    or without_non_mirror_losses < 0
    or without_non_mirror_decisive_matches != (without_non_mirror_wins + without_non_mirror_losses)
    or (
        with_non_mirror_decisive_matches = 0
        and (
            with_non_mirror_win_rate is not null
            or with_win_rate_ci_lower is not null
            or with_win_rate_ci_upper is not null
        )
    )
    or (
        with_non_mirror_decisive_matches > 0
        and (
            with_non_mirror_win_rate is null
            or with_win_rate_ci_lower is null
            or with_win_rate_ci_upper is null
            or with_win_rate_ci_lower < 0.0
            or with_win_rate_ci_lower > with_non_mirror_win_rate + 1e-9
            or with_non_mirror_win_rate > with_win_rate_ci_upper + 1e-9
            or with_win_rate_ci_upper > 1.0
        )
    )
    or (
        without_non_mirror_decisive_matches = 0
        and (
            without_non_mirror_win_rate is not null
            or without_win_rate_ci_lower is not null
            or without_win_rate_ci_upper is not null
        )
    )
    or (
        without_non_mirror_decisive_matches > 0
        and (
            without_non_mirror_win_rate is null
            or without_win_rate_ci_lower is null
            or without_win_rate_ci_upper is null
            or without_win_rate_ci_lower < 0.0
            or without_win_rate_ci_lower > without_non_mirror_win_rate + 1e-9
            or without_non_mirror_win_rate > without_win_rate_ci_upper + 1e-9
            or without_win_rate_ci_upper > 1.0
        )
    )
    or (
        (with_non_mirror_decisive_matches = 0 or without_non_mirror_decisive_matches = 0)
        and (
            win_rate_lift is not null
            or win_rate_lift_ci_lower is not null
            or win_rate_lift_ci_upper is not null
            or eb_win_rate_lift is not null
            or is_win_rate_lift_significant
        )
    )
    or (
        with_non_mirror_decisive_matches > 0
        and without_non_mirror_decisive_matches > 0
        and (
            win_rate_lift is null
            or win_rate_lift_ci_lower is null
            or win_rate_lift_ci_upper is null
            or eb_win_rate_lift is null
            or win_rate_lift_ci_lower < -1.0
            or win_rate_lift_ci_lower > win_rate_lift + 1e-9
            or win_rate_lift > win_rate_lift_ci_upper + 1e-9
            or win_rate_lift_ci_upper > 1.0
            or eb_win_rate_lift < -1.0
            or eb_win_rate_lift > 1.0
            or is_win_rate_lift_significant != (
                win_rate_lift_ci_lower > 0.0 or win_rate_lift_ci_upper < 0.0
            )
        )
    )
    or with_top_cut_field_entries < 0
    or with_top_cut_entries < 0
    or with_top_cut_entries > with_top_cut_field_entries
    or without_top_cut_field_entries < 0
    or without_top_cut_entries < 0
    or without_top_cut_entries > without_top_cut_field_entries
    or (
        (with_top_cut_field_entries = 0 or without_top_cut_field_entries = 0)
        and (
            top_cut_rate_lift is not null
            or top_cut_lift_ci_lower is not null
            or top_cut_lift_ci_upper is not null
            or is_top_cut_lift_significant
        )
    )
    or (
        with_top_cut_field_entries > 0
        and without_top_cut_field_entries > 0
        and (
            top_cut_rate_lift is null
            or top_cut_lift_ci_lower is null
            or top_cut_lift_ci_upper is null
            or top_cut_lift_ci_lower < -1.0
            or top_cut_lift_ci_lower > top_cut_rate_lift + 1e-9
            or top_cut_rate_lift > top_cut_lift_ci_upper + 1e-9
            or top_cut_lift_ci_upper > 1.0
            or is_top_cut_lift_significant != (
                top_cut_lift_ci_lower > 0.0 or top_cut_lift_ci_upper < 0.0
            )
        )
    )
