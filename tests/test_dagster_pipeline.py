"""Seam tests for Dagster (dagster-dbt) asset graph and Fail-Closed Release Gate."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from dagster import AssetKey

from analysis import (
    MANIFEST_FILENAME,
    AnalysisEngine,
    DeckCardInput,
    DeckDiagnosisQuery,
    MetaQuery,
    verify_release_bundle,
)
from orchestration import (
    CardIngestionConfigResource,
    ModelTrainingConfigResource,
    PipelinePathsResource,
    TournamentIngestionConfigResource,
    build_definitions,
    materialize_release_pipeline,
)
from scraper.card_catalog import InMemoryCardSource
from scraper.tournament_dataset import InMemoryTournamentSource

EXPECTED_DBT_MODELS = {
    "stg_card_prints",
    "stg_tournaments",
    "stg_entries",
    "stg_entry_cards",
    "stg_matches",
    "int_card_fingerprints",
    "int_tournament_eligibility",
    "int_eligible_decklist_entries",
    "int_match_perspectives",
    "dim_format_era",
    "dim_card",
    "dim_card_print",
    "dim_tournament",
    "fct_entries",
    "fct_entry_cards",
    "fct_matches",
    "mart_meta_summary",
    "mart_matchups",
    "mart_archetype_consensus",
    "mart_card_lift",
}


def _pokemon_html(
    *,
    name: str,
    element: str,
    hp: int,
    stage: str = "Basic",
    evolves_from: str = "",
    weakness: str = "Fighting",
    retreat: int = 1,
    attack_name: str = "Spark",
    attack_damage: str = "50",
    set_name: str = "Genetic Apex",
    set_id: str = "A1",
    number: str = "1",
    rarity_symbols: str = "◊◊◊◊",
) -> str:
    evolves_html = (
        f" - Evolves from <a href='#'>{evolves_from}</a>" if evolves_from else ""
    )
    return f"""
    <html><body>
      <div class="card-image"><img src="https://example.com/{set_id}_{number}.webp" /></div>
      <div class="card-text">
        <div class="card-text-section">
          <p class="card-text-title">
            <span class="card-text-name">{name}</span> - {element} - {hp} HP
          </p>
          <p class="card-text-type">Pokémon - {stage}{evolves_html}</p>
        </div>
        <div class="card-text-section">
          <div class="card-text-attack">
            <p class="card-text-attack-info">
              <span class="ptcg-symbol">CC</span> {attack_name} {attack_damage}
            </p>
            <p class="card-text-attack-effect">Deal {attack_damage} damage.</p>
          </div>
        </div>
        <div class="card-text-section card-text-wrr">
          Weakness: {weakness} | Retreat: {retreat}
        </div>
        <div class="card-text-section card-text-artist">Illustrated by Artist Test</div>
      </div>
      <div class="card-prints-current">
        <span class="text-lg">{set_name} ({set_id})</span>
        <div class="prints-current-details">
          <span>#{number} · {rarity_symbols} · Pikachu pack</span>
        </div>
      </div>
    </body></html>
    """


def _trainer_html(
    *,
    name: str,
    trainer_type: str,
    effect: str,
    set_name: str = "Genetic Apex",
    set_id: str = "A1",
    number: str = "200",
) -> str:
    return f"""
    <html><body>
      <div class="card-image"><img src="https://example.com/{set_id}_{number}.webp" /></div>
      <div class="card-text">
        <div class="card-text-section">
          <p class="card-text-title"><span class="card-text-name">{name}</span></p>
          <p class="card-text-type">Trainer - {trainer_type}</p>
        </div>
        <div class="card-text-section">{effect}</div>
        <div class="card-text-section card-text-artist">Illustrated by Artist Test</div>
      </div>
      <div class="card-prints-current">
        <span class="text-lg">{set_name} ({set_id})</span>
        <div class="prints-current-details">
          <span>#{number} · ◊◊ · Pikachu pack</span>
        </div>
      </div>
    </body></html>
    """


def _build_synthetic_sources(
    *,
    omit_set_a1: bool = False,
    invalid_entry_record: bool = False,
    inject_duplicate_trimmed_print_id: bool = False,
) -> tuple[InMemoryCardSource, InMemoryTournamentSource]:
    sets = [
        {"set_id": "A1", "name": "Genetic Apex", "release_date": "2026-09-01", "card_count": 286},
        {
            "set_id": "B1",
            "name": "Shining Horizon",
            "release_date": "2026-10-01",
            "card_count": 150,
        },
        {"set_id": "P-A", "name": "Promo-A", "release_date": "", "card_count": 50},
    ]

    specs: list[tuple[str, str, str]] = [
        (
            "A1",
            "96",
            _pokemon_html(
                name="Pikachu ex",
                element="Lightning",
                hp=120,
                weakness="Fighting",
                attack_name="Circle Circuit",
                attack_damage="90",
                set_name="Genetic Apex",
                set_id="A1",
                number="96",
            ),
        ),
        # Alt-art print of Pikachu ex (rules-equivalent -> deduplicates to same Card)
        (
            "A1",
            "259",
            _pokemon_html(
                name="Pikachu ex",
                element="Lightning",
                hp=120,
                weakness="Fighting",
                attack_name="Circle Circuit",
                attack_damage="90",
                set_name="Genetic Apex",
                set_id="A1",
                number="259",
                rarity_symbols="☆☆",
            ),
        ),
        (
            "A1",
            "104",
            _pokemon_html(
                name="Zapdos ex",
                element="Lightning",
                hp=130,
                weakness="Lightning",
                attack_name="Thundering Hurricane",
                attack_damage="50x",
                set_name="Genetic Apex",
                set_id="A1",
                number="104",
            ),
        ),
        (
            "A1",
            "94",
            _pokemon_html(
                name="Pikachu",
                element="Lightning",
                hp=60,
                weakness="Fighting",
                attack_name="Gnaw",
                attack_damage="20",
                set_name="Genetic Apex",
                set_id="A1",
                number="94",
                rarity_symbols="◊",
            ),
        ),
        (
            "A1",
            "95",
            _pokemon_html(
                name="Raichu",
                element="Lightning",
                hp=100,
                stage="Stage 1",
                evolves_from="Pikachu",
                weakness="Fighting",
                attack_name="Thunderbolt",
                attack_damage="140",
                set_name="Genetic Apex",
                set_id="A1",
                number="95",
                rarity_symbols="◊◊◊",
            ),
        ),
        (
            "A1",
            "225",
            _trainer_html(
                name="Sabrina",
                trainer_type="Supporter",
                effect="Switch out opponent's Active Pokemon.",
                set_name="Genetic Apex",
                set_id="A1",
                number="225",
            ),
        ),
        (
            "A1",
            "223",
            _trainer_html(
                name="Giovanni",
                trainer_type="Supporter",
                effect="Attacks deal +10 damage this turn.",
                set_name="Genetic Apex",
                set_id="A1",
                number="223",
            ),
        ),
        (
            "B1",
            "10",
            _pokemon_html(
                name="Darkrai ex",
                element="Darkness",
                hp=140,
                weakness="Grass",
                attack_name="Dark Prism",
                attack_damage="80",
                set_name="Shining Horizon",
                set_id="B1",
                number="10",
            ),
        ),
        (
            "B1",
            "11",
            _pokemon_html(
                name="Weavile ex",
                element="Darkness",
                hp=140,
                stage="Stage 1",
                evolves_from="Sneasel",
                weakness="Grass",
                attack_name="Scratching Nails",
                attack_damage="70",
                set_name="Shining Horizon",
                set_id="B1",
                number="11",
            ),
        ),
        (
            "B1",
            "20",
            _pokemon_html(
                name="Charizard ex",
                element="Fire",
                hp=180,
                stage="Stage 2",
                evolves_from="Charmeleon",
                weakness="Water",
                attack_name="Crimson Storm",
                attack_damage="200",
                set_name="Shining Horizon",
                set_id="B1",
                number="20",
            ),
        ),
        (
            "B1",
            "21",
            _pokemon_html(
                name="Moltres ex",
                element="Fire",
                hp=140,
                weakness="Lightning",
                attack_name="Inferno Dance",
                attack_damage="70",
                set_name="Shining Horizon",
                set_id="B1",
                number="21",
            ),
        ),
        (
            "B1",
            "147",
            _trainer_html(
                name="Giant Cape",
                trainer_type="Pokemon Tool",
                effect="Grant +20 max HP.",
                set_name="Shining Horizon",
                set_id="B1",
                number="147",
            ),
        ),
        (
            "B1",
            "148",
            _trainer_html(
                name="Rocky Helmet",
                trainer_type="Pokemon Tool",
                effect="Deal 20 damage when hit.",
                set_name="Shining Horizon",
                set_id="B1",
                number="148",
            ),
        ),
        (
            "B1",
            "150",
            _trainer_html(
                name="Cyrus",
                trainer_type="Supporter",
                effect="Switch in a damaged Benched Pokemon.",
                set_name="Shining Horizon",
                set_id="B1",
                number="150",
            ),
        ),
        (
            "P-A",
            "1",
            _trainer_html(
                name="Potion",
                trainer_type="Item",
                effect="Heal 20 damage.",
                set_name="Promo-A",
                set_id="P-A",
                number="1",
            ),
        ),
        (
            "P-A",
            "2",
            _trainer_html(
                name="X Speed",
                trainer_type="Item",
                effect="Reduce Retreat Cost by 1.",
                set_name="Promo-A",
                set_id="P-A",
                number="2",
            ),
        ),
        (
            "P-A",
            "5",
            _trainer_html(
                name="Poke Ball",
                trainer_type="Item",
                effect="Put a random Basic Pokemon into your hand.",
                set_name="Promo-A",
                set_id="P-A",
                number="5",
            ),
        ),
        (
            "P-A",
            "7",
            _trainer_html(
                name="Professor's Research",
                trainer_type="Supporter",
                effect="Draw 2 cards.",
                set_name="Promo-A",
                set_id="P-A",
                number="7",
            ),
        ),
    ]

    if omit_set_a1:
        sets = [item for item in sets if item["set_id"] != "A1"]
        specs = [spec for spec in specs if spec[0] != "A1"]

    if inject_duplicate_trimmed_print_id:
        # Distinct raw (set_id, number) passes Pandera, but trimmed print_id collides in dbt.
        sets.append(
            {
                "set_id": "A1 ",
                "name": "Genetic Apex Duplicate",
                "release_date": "2026-09-01",
                "card_count": 1,
            }
        )
        specs.append(
            (
                "A1 ",
                "96",
                _pokemon_html(
                    name="Pikachu ex",
                    element="Lightning",
                    hp=120,
                    weakness="Fighting",
                    attack_name="Circle Circuit",
                    attack_damage="90",
                    set_name="Genetic Apex",
                    set_id="A1 ",
                    number="96",
                ),
            )
        )

    card_urls: dict[str, list[str]] = {item["set_id"]: [] for item in sets}
    card_pages: dict[str, str | BaseException] = {}
    for set_id, number, html in specs:
        url = f"https://pocket.limitlesstcg.com/cards/{set_id}/{number}"
        card_urls[set_id].append(url)
        card_pages[url] = html

    card_source = InMemoryCardSource(
        sets=sets,
        card_urls=card_urls,
        card_pages=card_pages,
    )

    def _c(set_code: str, number: str, name: str, count: int) -> dict[str, Any]:
        return {"set": set_code, "number": number, "name": name, "count": count}

    shared_trainers = [
        _c("P-A", "7", "Professor's Research", 2),
        _c("P-A", "5", "Poke Ball", 2),
        _c("A1", "225", "Sabrina", 2),
        _c("P-A", "2", "X Speed", 2),
        _c("B1", "150", "Cyrus", 2),
        _c("A1", "223", "Giovanni", 2),
    ]
    pika_deck = {
        "pokemon": [
            _c("A1", "96", "Pikachu ex", 2),
            _c("A1", "104", "Zapdos ex", 2),
            _c("A1", "94", "Pikachu", 2),
            _c("A1", "95", "Raichu", 2),
        ],
        "trainer": shared_trainers,
    }
    darkrai_deck = {
        "pokemon": [
            _c("B1", "10", "Darkrai ex", 2),
            _c("B1", "11", "Weavile ex", 2),
        ],
        "trainer": [
            *shared_trainers,
            _c("B1", "147", "Giant Cape", 2),
            _c("B1", "148", "Rocky Helmet", 2),
        ],
    }
    charizard_deck = {
        "pokemon": [
            _c("B1", "20", "Charizard ex", 2),
            _c("B1", "21", "Moltres ex", 2),
        ],
        "trainer": [
            *shared_trainers,
            _c("P-A", "1", "Potion", 2),
            _c("B1", "147", "Giant Cape", 2),
        ],
    }

    def _entry(
        player: str,
        arch_id: str,
        arch_name: str,
        placing: int,
        decklist: dict[str, Any],
        *,
        wins: int = 3,
    ) -> dict[str, Any]:
        return {
            "player": player,
            "name": player,
            "placing": placing,
            "record": {"wins": wins, "losses": 1, "ties": 0},
            "deck": {"id": arch_id, "name": arch_name},
            "decklist": decklist,
        }

    def _repeat(
        p1: str, p2: str, p1_wins: int, p2_wins: int, start_round: int = 1
    ) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        rnd = start_round
        for _ in range(p1_wins):
            rows.append(
                {
                    "round": rnd,
                    "phase": 1,
                    "table": 1,
                    "player1": p1,
                    "player2": p2,
                    "winner": p1,
                }
            )
            rnd += 1
        for _ in range(p2_wins):
            rows.append(
                {
                    "round": rnd,
                    "phase": 1,
                    "table": 1,
                    "player1": p1,
                    "player2": p2,
                    "winner": p2,
                }
            )
            rnd += 1
        return rows

    tournaments = [
        {
            "id": "t_day1_major",
            "game": "POCKET",
            "name": "B1 Opening Major",
            "date": "2026-10-10T12:00:00.000Z",
            "format": "STANDARD",
            "players": 160,
            "organizerId": 1,
        },
        {
            "id": "t_day2_std",
            "game": "POCKET",
            "name": "B1 Follow-up Standard",
            "date": "2026-10-20T12:00:00.000Z",
            "format": "STANDARD",
            "players": 72,
            "organizerId": 2,
        },
    ]

    standings = {
        "t_day1_major": [
            _entry(
                "p1",
                "pikachu-ex",
                "Pikachu ex",
                1,
                pika_deck,
                wins=-1 if invalid_entry_record else 3,
            ),
            _entry("d1", "darkrai-ex", "Darkrai ex", 2, darkrai_deck),
            _entry("z1", "charizard-ex", "Charizard ex", 3, charizard_deck),
        ],
        "t_day2_std": [
            _entry("p2", "pikachu-ex", "Pikachu ex", 1, pika_deck),
            _entry("d2", "darkrai-ex", "Darkrai ex", 2, darkrai_deck),
            _entry("z2", "charizard-ex", "Charizard ex", 3, charizard_deck),
        ],
    }

    day1_pairings = [
        *_repeat("p1", "z1", 8, 2, start_round=1),
        *_repeat("p1", "d1", 2, 8, start_round=20),
        *_repeat("d1", "z1", 5, 5, start_round=40),
    ]
    day2_pairings = [
        *_repeat("p2", "z2", 6, 2, start_round=1),
        *_repeat("p2", "d2", 2, 6, start_round=20),
    ]

    tournament_source = InMemoryTournamentSource(
        tournaments=tournaments,
        standings=standings,
        pairings={"t_day1_major": day1_pairings, "t_day2_std": day2_pairings},
    )
    return card_source, tournament_source


def _make_paths(
    tmp_path: Path, *, release_version: str = "v20261231-test"
) -> PipelinePathsResource:
    return PipelinePathsResource(
        data_dir=str(tmp_path / "data"),
        bronze_dir=str(tmp_path / "data" / "bronze"),
        staging_dir=str(tmp_path / "staging"),
        release_dir=str(tmp_path / "release"),
        dbt_target_dir=str(tmp_path / "dbt_target"),
        release_version=release_version,
    )


def test_dagster_definitions_load_full_asset_lineage() -> None:
    defs = build_definitions()
    asset_graph = defs.resolve_asset_graph()
    all_keys = set(asset_graph.get_all_asset_keys())

    # Bronze ingestion & Pandera quality gate assets
    required_bronze_keys = {
        AssetKey(["raw_card_catalog"]),
        AssetKey(["raw_tournament_bronze"]),
        AssetKey(["bronze", "cards"]),
        AssetKey(["bronze", "tournaments"]),
        AssetKey(["bronze", "entries"]),
        AssetKey(["bronze", "entry_cards"]),
        AssetKey(["bronze", "matches"]),
    }
    assert required_bronze_keys.issubset(all_keys)

    # Every dbt staging, intermediate, and mart model is represented
    dbt_keys = {AssetKey([name]) for name in EXPECTED_DBT_MODELS}
    assert dbt_keys.issubset(all_keys)

    # ML training & Fail-Closed Release Gate assets
    assert AssetKey(["matchup_lgbm_model"]) in all_keys
    assert AssetKey(["release_bundle"]) in all_keys

    # Lineage connects ingestion -> Pandera gate -> dbt staging -> dbt marts -> ML -> Release Gate
    assert (
        AssetKey(["raw_card_catalog"])
        in asset_graph.get(AssetKey(["bronze", "cards"])).parent_keys
    )
    assert (
        AssetKey(["bronze", "cards"])
        in asset_graph.get(AssetKey(["stg_card_prints"])).parent_keys
    )
    assert (
        AssetKey(["bronze", "tournaments"])
        in asset_graph.get(AssetKey(["stg_tournaments"])).parent_keys
    )
    assert (
        AssetKey(["bronze", "matches"]) in asset_graph.get(AssetKey(["stg_matches"])).parent_keys
    )

    ml_parents = asset_graph.get(AssetKey(["matchup_lgbm_model"])).parent_keys
    assert {
        AssetKey(["dim_card"]),
        AssetKey(["fct_entries"]),
        AssetKey(["fct_entry_cards"]),
        AssetKey(["fct_matches"]),
    }.issubset(ml_parents)

    release_parents = asset_graph.get(AssetKey(["release_bundle"])).parent_keys
    assert AssetKey(["matchup_lgbm_model"]) in release_parents
    assert {
        AssetKey(["mart_meta_summary"]),
        AssetKey(["mart_matchups"]),
        AssetKey(["mart_archetype_consensus"]),
        AssetKey(["mart_card_lift"]),
    }.issubset(release_parents)


def test_dagster_end_to_end_materialization_produces_verified_release_bundle(
    tmp_path: Path,
) -> None:
    card_source, tournament_source = _build_synthetic_sources()
    paths = _make_paths(tmp_path, release_version="v20261231-e2e")

    run_result = materialize_release_pipeline(
        paths=paths,
        card_config=CardIngestionConfigResource(concurrency=1, incremental=False, resume=False),
        tournament_config=TournamentIngestionConfigResource(
            after="2026-09-01",
            before="2026-12-31",
        ),
        model_config=ModelTrainingConfigResource(random_state=42),
        card_source=card_source,
        tournament_source=tournament_source,
    )

    assert run_result.success, (
        f"Failed steps={run_result.failed_steps}, errors={run_result.error_messages}"
    )
    assert run_result.manifest_path == Path(paths.release_dir) / MANIFEST_FILENAME

    manifest = verify_release_bundle(Path(paths.release_dir), require_model=True)
    assert manifest.release_version == "v20261231-e2e"
    assert manifest.dataset.date_start == "2026-10-10"
    assert manifest.dataset.date_end == "2026-10-20"
    assert manifest.dataset.eligible_tournaments == 2
    assert manifest.dataset.total_entries == 6
    assert manifest.dataset.total_matches == 46
    assert manifest.dataset.card_prints == 18
    assert manifest.dataset.cards == 17  # A1-96 & A1-259 deduplicated into one Pikachu ex Card
    assert manifest.dataset.format_eras == ("A1", "B1")
    assert manifest.dataset.latest_format_era_id == "B1"

    assert manifest.model is not None
    assert manifest.model.artifact_version == 2
    assert manifest.model.benchmark.n_train_matches == 30
    assert manifest.model.benchmark.n_test_matches == 16
    assert manifest.model.benchmark.lightgbm.log_loss > 0.0

    # Published Release artifacts assemble a fully working AnalysisEngine with ML
    engine = AnalysisEngine.from_duckdb(
        Path(paths.release_dir) / manifest.duckdb_artifact.filename,
        model_path=Path(paths.release_dir) / manifest.model_artifact.filename,  # type: ignore[union-attr]
    )
    overview = engine.meta_overview(MetaQuery(format_era_id="B1"))
    assert overview.eligible_tournaments == 2
    assert len(overview.archetypes) == 3

    diagnosis = engine.diagnose_deck(
        DeckDiagnosisQuery(
            cards=(
                DeckCardInput("A1-259", 2),
                DeckCardInput("A1-104", 2),
                DeckCardInput("A1-94", 2),
                DeckCardInput("A1-95", 2),
                DeckCardInput("P-A-7", 2),
                DeckCardInput("P-A-5", 2),
                DeckCardInput("A1-225", 2),
                DeckCardInput("P-A-2", 2),
                DeckCardInput("B1-150", 2),
                DeckCardInput("A1-223", 2),
            ),
            format_era_id="B1",
        )
    )
    assert diagnosis.validation.is_valid
    assert diagnosis.archetype_id == "pikachu-ex"
    assert diagnosis.ml_available is True
    assert diagnosis.ml_win_rate is not None


def test_fail_closed_gate_blocks_release_on_per_set_shrink_guard(tmp_path: Path) -> None:
    paths = _make_paths(tmp_path, release_version="v20261231-shrink")
    data_dir = Path(paths.data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)
    # Seed an established catalog containing set A1 so omitting A1 triggers per-set shrink guard.
    (data_dir / "cards.json").write_text(
        json.dumps(
            [
                {
                    "url": "https://pocket.limitlesstcg.com/cards/A1/96",
                    "set_id": "A1",
                    "number": "96",
                    "name": "Pikachu ex",
                    "card_type": "pokemon",
                },
                {
                    "url": "https://pocket.limitlesstcg.com/cards/A1/104",
                    "set_id": "A1",
                    "number": "104",
                    "name": "Zapdos ex",
                    "card_type": "pokemon",
                },
            ]
        ),
        encoding="utf-8",
    )

    card_source, tournament_source = _build_synthetic_sources(omit_set_a1=True)
    run_result = materialize_release_pipeline(
        paths=paths,
        card_config=CardIngestionConfigResource(
            concurrency=1, incremental=False, resume=False, allow_shrink=False
        ),
        tournament_config=TournamentIngestionConfigResource(
            after="2026-09-01", before="2026-12-31"
        ),
        card_source=card_source,
        tournament_source=tournament_source,
    )

    assert not run_result.success
    assert run_result.manifest_path is None
    assert "raw_card_catalog" in run_result.failed_steps
    assert not (Path(paths.release_dir) / MANIFEST_FILENAME).exists()


def test_fail_closed_gate_blocks_release_on_pandera_validation_failure(tmp_path: Path) -> None:
    paths = _make_paths(tmp_path, release_version="v20261231-pandera")
    card_source, tournament_source = _build_synthetic_sources(invalid_entry_record=True)

    run_result = materialize_release_pipeline(
        paths=paths,
        card_config=CardIngestionConfigResource(concurrency=1, incremental=False, resume=False),
        tournament_config=TournamentIngestionConfigResource(
            after="2026-09-01", before="2026-12-31"
        ),
        card_source=card_source,
        tournament_source=tournament_source,
    )

    assert not run_result.success
    assert run_result.manifest_path is None
    assert "raw_tournament_bronze" in run_result.failed_steps
    assert not (Path(paths.release_dir) / MANIFEST_FILENAME).exists()


def test_fail_closed_gate_blocks_release_on_dbt_test_failure(tmp_path: Path) -> None:
    paths = _make_paths(tmp_path, release_version="v20261231-dbttest")
    # Seed a sentinel file in release_dir to verify prior release files stay untouched on failure.
    release_dir = Path(paths.release_dir)
    release_dir.mkdir(parents=True, exist_ok=True)
    prior_marker = release_dir / "previous_verified.txt"
    prior_marker.write_text("v-prev", encoding="utf-8")

    card_source, tournament_source = _build_synthetic_sources(
        inject_duplicate_trimmed_print_id=True
    )

    run_result = materialize_release_pipeline(
        paths=paths,
        card_config=CardIngestionConfigResource(concurrency=1, incremental=False, resume=False),
        tournament_config=TournamentIngestionConfigResource(
            after="2026-09-01", before="2026-12-31"
        ),
        card_source=card_source,
        tournament_source=tournament_source,
    )

    assert not run_result.success
    assert run_result.manifest_path is None
    assert any("ptcg_dbt_analytics" in step for step in run_result.failed_steps)
    assert not (release_dir / MANIFEST_FILENAME).exists()
    assert prior_marker.read_text(encoding="utf-8") == "v-prev"
