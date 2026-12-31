-- Normalize valid matches (excluding byes, unplayed, and non-standard tournaments)
-- into bidirectional player perspectives for downstream meta, matchup, and lift marts.
with valid_matches as (
    select
        m.match_id,
        m.tournament_id,
        m.round_number,
        m.phase,
        m.player1_id,
        m.player2_id,
        m.winner_player_id,
        m.result_status,
        t.tournament_date,
        t.tournament_week,
        t.format_era_id,
        t.tournament_tier,
        t.is_eligible
    from {{ ref('stg_matches') }} as m
    inner join {{ ref('dim_tournament') }} as t
        on m.tournament_id = t.tournament_id
    where
        m.result_status in ('win', 'draw')
        and m.player2_id is not null
),

entries as (
    select
        entry_id,
        tournament_id,
        player_id,
        archetype_id,
        archetype_name
    from {{ ref('fct_entries') }}
),

joined_matches as (
    select
        m.match_id,
        m.tournament_id,
        m.tournament_date,
        m.tournament_week,
        m.format_era_id,
        m.tournament_tier,
        m.is_eligible,
        m.round_number,
        m.phase,
        m.result_status,
        m.winner_player_id,
        e1.entry_id as p1_entry_id,
        e1.player_id as p1_id,
        e1.archetype_id as p1_archetype_id,
        e1.archetype_name as p1_archetype_name,
        e2.entry_id as p2_entry_id,
        e2.player_id as p2_id,
        e2.archetype_id as p2_archetype_id,
        e2.archetype_name as p2_archetype_name
    from valid_matches as m
    inner join entries as e1
        on m.tournament_id = e1.tournament_id
        and m.player1_id = e1.player_id
    inner join entries as e2
        on m.tournament_id = e2.tournament_id
        and m.player2_id = e2.player_id
    where m.player1_id != m.player2_id
),

p1_perspective as (
    select
        match_id || ':p1' as match_perspective_id,
        match_id,
        'p1' as perspective,
        tournament_id,
        tournament_date,
        tournament_week,
        format_era_id,
        tournament_tier,
        is_eligible,
        round_number,
        phase,
        p1_entry_id as entry_id,
        p2_entry_id as opponent_entry_id,
        p1_id as player_id,
        p2_id as opponent_player_id,
        p1_archetype_id as archetype_id,
        p1_archetype_name as archetype_name,
        p2_archetype_id as opponent_archetype_id,
        p2_archetype_name as opponent_archetype_name,
        result_status,
        case
            when result_status = 'draw' then 'draw'
            when winner_player_id = p1_id then 'win'
            else 'loss'
        end as outcome,
        (result_status = 'win' and winner_player_id = p1_id) as is_win,
        (result_status = 'win' and winner_player_id = p2_id) as is_loss,
        (result_status = 'draw') as is_draw,
        (
            p1_archetype_id = p2_archetype_id
            and p1_archetype_id != 'unclassified'
        ) as is_mirror
    from joined_matches
),

p2_perspective as (
    select
        match_id || ':p2' as match_perspective_id,
        match_id,
        'p2' as perspective,
        tournament_id,
        tournament_date,
        tournament_week,
        format_era_id,
        tournament_tier,
        is_eligible,
        round_number,
        phase,
        p2_entry_id as entry_id,
        p1_entry_id as opponent_entry_id,
        p2_id as player_id,
        p1_id as opponent_player_id,
        p2_archetype_id as archetype_id,
        p2_archetype_name as archetype_name,
        p1_archetype_id as opponent_archetype_id,
        p1_archetype_name as opponent_archetype_name,
        result_status,
        case
            when result_status = 'draw' then 'draw'
            when winner_player_id = p2_id then 'win'
            else 'loss'
        end as outcome,
        (result_status = 'win' and winner_player_id = p2_id) as is_win,
        (result_status = 'win' and winner_player_id = p1_id) as is_loss,
        (result_status = 'draw') as is_draw,
        (
            p1_archetype_id = p2_archetype_id
            and p1_archetype_id != 'unclassified'
        ) as is_mirror
    from joined_matches
)

select * from p1_perspective
union all
select * from p2_perspective
