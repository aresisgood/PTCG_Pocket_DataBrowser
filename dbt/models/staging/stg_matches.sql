with raw_matches as (
    select * from {{ source('bronze', 'matches') }}
)

select
    trim(tournament_id) || ':' || cast(match_index as varchar) as match_id,
    trim(tournament_id) as tournament_id,
    cast(match_index as integer) as match_index,
    cast(round as integer) as round_number,
    cast(phase_code as integer) as phase_code,
    lower(trim(phase)) as phase,
    cast(table_number as integer) as table_number,
    nullif(trim(bracket_match), '') as bracket_match,
    trim(player1_id) as player1_id,
    nullif(trim(player2_id), '') as player2_id,
    nullif(trim(winner_player_id), '') as winner_player_id,
    lower(trim(result_status)) as result_status,
    trim(year_month) as year_month
from raw_matches
qualify row_number() over (
    partition by trim(tournament_id), cast(match_index as integer)
    order by cast(match_index as integer)
) = 1
