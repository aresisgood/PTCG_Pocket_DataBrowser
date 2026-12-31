with staged as (
    select * from {{ ref('stg_card_prints') }}
),

fingerprinted as (
    select
        *,
        substr(
            sha256(
                to_json(
                    struct_pack(
                        card_name := card_name,
                        card_type := card_type,
                        trainer_type := trainer_type,
                        element := element,
                        stage := stage,
                        evolves_from := evolves_from,
                        hp := coalesce(hp, -1),
                        weakness := weakness,
                        retreat_cost := retreat_cost,
                        ability_name := ability_name,
                        ability_text := ability_text,
                        attacks_json := attacks_json,
                        effect := effect
                    )
                )
            ),
            1,
            16
        ) as card_id
    from staged
),

ranked as (
    select
        *,
        row_number() over (
            partition by card_id
            order by
                set_release_date asc nulls last,
                set_id asc,
                card_number_int asc nulls last,
                number asc,
                print_id asc
        ) as print_rank
    from fingerprinted
)

select
    *,
    print_rank = 1 as is_canonical_print
from ranked
