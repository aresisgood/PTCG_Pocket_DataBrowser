with top_cut_players as (
    select distinct
        tournament_id,
        player1_id as player_id
    from {{ ref('stg_matches') }}
    where
        phase = 'top_cut'
        and result_status in ('win', 'draw')
    union
    select distinct
        tournament_id,
        player2_id as player_id
    from {{ ref('stg_matches') }}
    where
        phase = 'top_cut'
        and result_status in ('win', 'draw')
        and player2_id is not null
)

select
    e.entry_id,
    e.tournament_id,
    e.player_id,
    e.player_name,
    e.country,
    t.tournament_date,
    t.tournament_week,
    t.format_era_id,
    t.tournament_tier,
    t.is_eligible,
    e."placing",
    e.wins,
    e.losses,
    e.ties,
    e.drop_round,
    e.archetype_id,
    e.archetype_name,
    e.is_unclassified,
    (tcp.player_id is not null) as made_top_cut,
    e.has_decklist,
    e.decklist_card_count,
    e.is_multi_deck
from {{ ref('stg_entries') }} as e
inner join {{ ref('dim_tournament') }} as t
    on e.tournament_id = t.tournament_id
left join top_cut_players as tcp
    on e.tournament_id = tcp.tournament_id
    and e.player_id = tcp.player_id
order by t.tournament_date desc, e.tournament_id asc, e."placing" asc nulls last, e.player_id asc
