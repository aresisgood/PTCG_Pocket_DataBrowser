with tournaments as (
    select * from {{ ref('stg_tournaments') }}
),

eras as (
    select
        format_era_id,
        era_name,
        era_start_date,
        era_end_date
    from {{ ref('dim_format_era') }}
),

phase_presence as (
    select
        tournament_id,
        coalesce(bool_or(phase = 'swiss'), false) as has_swiss,
        coalesce(bool_or(phase = 'top_cut'), false) as has_top_cut
    from {{ ref('stg_matches') }}
    where result_status in ('win', 'draw')
    group by tournament_id
)

select
    t.tournament_id,
    t.tournament_name,
    t.game,
    t.tournament_timestamp,
    t.tournament_date,
    cast(date_trunc('week', t.tournament_date) as date) as tournament_week,
    t.raw_format,
    t.format,
    (t.raw_format is null or t.raw_format = 'STANDARD') as is_standard_format,
    t.players,
    t.organizer_id,
    case
        when t.players >= 128 then 'Major'
        when t.players >= 50 then 'Standard'
        else 'Small'
    end as tournament_tier,
    (
        (t.raw_format is null or t.raw_format = 'STANDARD')
        and t.players >= 50
    ) as is_eligible,
    e.format_era_id,
    e.era_name,
    coalesce(pp.has_swiss, false) as has_swiss,
    coalesce(pp.has_top_cut, false) as has_top_cut
from tournaments as t
left join eras as e
    on t.tournament_date >= e.era_start_date
    and (e.era_end_date is null or t.tournament_date <= e.era_end_date)
left join phase_presence as pp
    on t.tournament_id = pp.tournament_id
