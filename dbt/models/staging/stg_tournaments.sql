with raw_tournaments as (
    select * from {{ source('bronze', 'tournaments') }}
),

deduped as (
    select
        trim(tournament_id) as tournament_id,
        trim(name) as tournament_name,
        upper(trim(game)) as game,
        trim(date) as tournament_timestamp,
        cast(tournament_date as date) as tournament_date,
        nullif(upper(trim(format)), '') as raw_format,
        cast(players as integer) as players,
        cast(organizer_id as bigint) as organizer_id,
        trim(year_month) as year_month
    from raw_tournaments
    qualify row_number() over (
        partition by trim(tournament_id)
        order by trim(date) desc
    ) = 1
)

select
    tournament_id,
    tournament_name,
    game,
    tournament_timestamp,
    tournament_date,
    raw_format,
    coalesce(raw_format, 'STANDARD') as format,
    players,
    organizer_id,
    year_month
from deduped
