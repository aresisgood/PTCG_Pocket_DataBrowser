-- Ensure Format Era intervals are contiguous, non-overlapping, and have exactly one current era.
with ordered as (
    select
        format_era_id,
        era_order,
        era_start_date,
        era_end_date,
        is_current_era,
        lead(era_start_date) over (order by era_order asc) as next_start_date
    from {{ ref('dim_format_era') }}
),

interval_violations as (
    select
        format_era_id,
        'invalid_interval' as violation_type
    from ordered
    where
        (era_end_date is not null and era_end_date < era_start_date)
        or (next_start_date is not null and era_end_date is null)
        or (next_start_date is not null and era_end_date + interval 1 day != next_start_date)
        or (next_start_date is null and not is_current_era)
        or (next_start_date is not null and is_current_era)
),

current_era_count_violation as (
    select
        'GLOBAL' as format_era_id,
        'invalid_current_era_count' as violation_type
    from {{ ref('dim_format_era') }}
    having count(*) > 0 and sum(case when is_current_era then 1 else 0 end) != 1
)

select * from interval_violations
union all
select * from current_era_count_violation
