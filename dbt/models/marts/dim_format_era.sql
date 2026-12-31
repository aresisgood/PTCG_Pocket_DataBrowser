with dated_sets as (
    select
        set_id,
        max(set_name) as set_name,
        min(set_release_date) as set_release_date,
        max(set_card_count) as set_card_count
    from {{ ref('stg_card_prints') }}
    where set_release_date is not null
    group by set_id
),

ranked_sets_per_date as (
    select
        set_id,
        set_name,
        set_release_date,
        set_card_count,
        row_number() over (
            partition by set_release_date
            order by set_card_count desc nulls last, set_id asc
        ) as set_priority
    from dated_sets
),

eras_by_date as (
    select
        max(case when set_priority = 1 then set_id end) as format_era_id,
        max(case when set_priority = 1 then set_name end) as era_name,
        set_release_date as era_start_date,
        string_agg(set_id, ',' order by set_priority asc, set_id asc) as set_ids,
        string_agg(set_name, ', ' order by set_priority asc, set_id asc) as set_names,
        count(*) as set_count
    from ranked_sets_per_date
    group by set_release_date
),

ordered_eras as (
    select
        format_era_id,
        era_name,
        row_number() over (order by era_start_date asc) as era_order,
        era_start_date,
        cast(
            lead(era_start_date) over (order by era_start_date asc) - interval 1 day
            as date
        ) as era_end_date,
        set_ids,
        set_names,
        set_count
    from eras_by_date
)

select
    format_era_id,
    era_name,
    era_order,
    era_start_date,
    era_end_date,
    era_end_date is null as is_current_era,
    set_ids,
    set_names,
    set_count
from ordered_eras
order by era_order
