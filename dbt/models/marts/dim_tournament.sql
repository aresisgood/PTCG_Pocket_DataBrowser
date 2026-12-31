select
    tournament_id,
    tournament_name,
    game,
    tournament_timestamp,
    tournament_date,
    tournament_week,
    format,
    players,
    organizer_id,
    tournament_tier,
    is_eligible,
    format_era_id,
    era_name,
    has_swiss,
    has_top_cut
from {{ ref('int_tournament_eligibility') }}
where is_standard_format
order by tournament_date desc, tournament_id asc
