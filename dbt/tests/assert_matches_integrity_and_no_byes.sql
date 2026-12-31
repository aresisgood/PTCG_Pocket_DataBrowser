-- Ensure fct_matches excludes byes/unplayed and maintains strict bidirectional symmetry.
with row_violations as (
    select
        match_id,
        'invalid_row_flags' as violation_type
    from {{ ref('fct_matches') }}
    where
        result_status not in ('win', 'draw')
        or player_id = opponent_player_id
        or entry_id = opponent_entry_id
        or (
            cast(is_win as integer)
            + cast(is_loss as integer)
            + cast(is_draw as integer)
        ) != 1
        or (is_draw and result_status != 'draw')
        or (not is_draw and result_status != 'win')
        or (
            is_mirror != (
                archetype_id = opponent_archetype_id
                and archetype_id != 'unclassified'
            )
        )
),

pair_violations as (
    select
        match_id,
        'broken_bidirectional_pair' as violation_type
    from {{ ref('fct_matches') }}
    group by match_id
    having
        count(*) != 2
        or count(distinct perspective) != 2
        or count(distinct is_mirror) != 1
        or count(distinct result_status) != 1
        or (
            max(result_status) = 'win'
            and (
                sum(case when is_win then 1 else 0 end) != 1
                or sum(case when is_loss then 1 else 0 end) != 1
                or sum(case when is_draw then 1 else 0 end) != 0
            )
        )
        or (
            max(result_status) = 'draw'
            and (
                sum(case when is_draw then 1 else 0 end) != 2
                or sum(case when is_win then 1 else 0 end) != 0
                or sum(case when is_loss then 1 else 0 end) != 0
            )
        )
)

select * from row_violations
union all
select * from pair_violations
