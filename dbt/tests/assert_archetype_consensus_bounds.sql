-- Ensure mart_archetype_consensus adoption rates stay in [0, 1] and average copies stay in (0, 2].
select
    archetype_consensus_id
from {{ ref('mart_archetype_consensus') }}
where
    archetype_entries < 1
    or entries_with_card < 1
    or entries_with_card > archetype_entries
    or total_copies < entries_with_card
    or total_copies > (entries_with_card * 2)
    or adoption_rate < 0.0
    or adoption_rate > 1.0
    or avg_copies_when_included <= 0.0
    or avg_copies_when_included > 2.0
    or avg_copies_overall <= 0.0
    or avg_copies_overall > 2.0
    or avg_copies_overall > (avg_copies_when_included + 1e-9)
    or abs(adoption_rate - (cast(entries_with_card as double) / archetype_entries)) > 1e-9
    or abs(avg_copies_overall - (adoption_rate * avg_copies_when_included)) > 1e-9
