"""Self-contained synthetic Fail-Closed Release builder for CI dbt build & Docker smoke checks."""

from __future__ import annotations

import argparse
import tempfile
from pathlib import Path
from typing import Any

from analysis import ReleaseManifest, verify_release_bundle
from project_config import DBT_PROJECT_DIR
from scraper.card_catalog import InMemoryCardSource
from scraper.tournament_dataset import InMemoryTournamentSource

from .definitions import materialize_release_pipeline
from .resources import (
    CardIngestionConfigResource,
    ModelTrainingConfigResource,
    PipelinePathsResource,
    TournamentIngestionConfigResource,
)


def _pokemon_html(
    *,
    name: str,
    element: str,
    hp: int,
    weakness: str,
    retreat: int = 1,
    attack_name: str = "Strike",
    attack_damage: str = "60",
    set_name: str = "Genetic Apex",
    set_id: str = "A1",
    number: str = "1",
    rarity_symbols: str = "◊◊◊◊",
) -> str:
    return f"""
    <html><body>
      <div class="card-image"><img src="https://example.com/{set_id}_{number}.webp" /></div>
      <div class="card-text">
        <div class="card-text-section">
          <p class="card-text-title">
            <span class="card-text-name">{name}</span> - {element} - {hp} HP
          </p>
          <p class="card-text-type">Pokémon - Basic</p>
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
        <div class="card-text-section card-text-artist">Illustrated by Smoke Artist</div>
      </div>
      <div class="card-prints-current">
        <span class="text-lg">{set_name} ({set_id})</span>
        <div class="prints-current-details">
          <span>#{number} · {rarity_symbols} · Smoke pack</span>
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
        <div class="card-text-section card-text-artist">Illustrated by Smoke Artist</div>
      </div>
      <div class="card-prints-current">
        <span class="text-lg">{set_name} ({set_id})</span>
        <div class="prints-current-details">
          <span>#{number} · ◊◊ · Smoke pack</span>
        </div>
      </div>
    </body></html>
    """


def _build_synthetic_sources() -> tuple[InMemoryCardSource, InMemoryTournamentSource]:
    sets = [
        {"set_id": "A1", "name": "Genetic Apex", "release_date": "2026-09-01", "card_count": 286},
        {
            "set_id": "B1",
            "name": "Shining Horizon",
            "release_date": "2026-10-01",
            "card_count": 150,
        },
    ]

    pokemon_specs = [
        (
            "A1", "1", "Genetic Apex", "Pikachu ex",
            "Lightning", 120, "Fighting", "Circle Circuit", "90",
        ),
        (
            "A1", "2", "Genetic Apex", "Zapdos ex",
            "Lightning", 130, "Lightning", "Thundering Hurricane", "100",
        ),
        (
            "A1", "3", "Genetic Apex", "Charizard ex",
            "Fire", 180, "Water", "Crimson Storm", "150",
        ),
        (
            "A1", "4", "Genetic Apex", "Moltres ex",
            "Fire", 140, "Lightning", "Inferno Dance", "70",
        ),
        (
            "B1", "1", "Shining Horizon", "Darkrai ex",
            "Darkness", 140, "Grass", "Dark Prism", "80",
        ),
        (
            "B1", "2", "Shining Horizon", "Weavile ex",
            "Darkness", 140, "Grass", "Scratching Nails", "70",
        ),
        (
            "B1", "3", "Shining Horizon", "Celebi ex",
            "Grass", 130, "Fire", "Powerful Bloom", "100",
        ),
        (
            "B1", "4", "Shining Horizon", "Exeggutor ex",
            "Grass", 160, "Fire", "Tropical Swing", "80",
        ),
    ]
    trainer_specs = [
        ("A1", "201", "Genetic Apex", "Professor's Research", "Supporter", "Draw 2 cards."),
        ("A1", "202", "Genetic Apex", "Sabrina", "Supporter", "Switch opponent Active Pokemon."),
        (
            "A1", "203", "Genetic Apex", "Poké Ball",
            "Item", "Put a random Basic Pokemon into your hand.",
        ),
        ("A1", "204", "Genetic Apex", "X Speed", "Item", "Reduce Retreat Cost by 1."),
        ("A1", "205", "Genetic Apex", "Potion", "Item", "Heal 20 damage from 1 of your Pokemon."),
        ("A1", "206", "Genetic Apex", "Red Card", "Item", "Opponent shuffles hand and draws 3."),
        ("A1", "207", "Genetic Apex", "Giovanni", "Supporter", "Attacks do +10 damage this turn."),
        (
            "B1", "201", "Shining Horizon", "Cyrus",
            "Supporter", "Switch in a damaged Benched Pokemon.",
        ),
        (
            "B1", "202", "Shining Horizon", "Giant Cape",
            "Pokemon Tool", "Add +20 HP to attached Pokemon.",
        ),
    ]

    card_urls: dict[str, list[str]] = {"A1": [], "B1": []}
    card_pages: dict[str, str | BaseException] = {}
    for set_id, number, set_name, name, element, hp, weakness, atk, dmg in pokemon_specs:
        url = f"https://pocket.limitlesstcg.com/cards/{set_id}/{number}"
        card_urls[set_id].append(url)
        card_pages[url] = _pokemon_html(
            name=name,
            element=element,
            hp=hp,
            weakness=weakness,
            attack_name=atk,
            attack_damage=dmg,
            set_name=set_name,
            set_id=set_id,
            number=number,
        )
    for set_id, number, set_name, name, t_type, effect in trainer_specs:
        url = f"https://pocket.limitlesstcg.com/cards/{set_id}/{number}"
        card_urls[set_id].append(url)
        card_pages[url] = _trainer_html(
            name=name,
            trainer_type=t_type,
            effect=effect,
            set_name=set_name,
            set_id=set_id,
            number=number,
        )

    base_trainers = [
        {"set": "A1", "number": "201", "name": "Professor's Research", "count": 2},
        {"set": "A1", "number": "202", "name": "Sabrina", "count": 2},
        {"set": "A1", "number": "203", "name": "Poké Ball", "count": 2},
        {"set": "A1", "number": "204", "name": "X Speed", "count": 2},
        {"set": "A1", "number": "205", "name": "Potion", "count": 2},
        {"set": "B1", "number": "201", "name": "Cyrus", "count": 2},
        {"set": "B1", "number": "202", "name": "Giant Cape", "count": 2},
    ]

    def _deck(p1: tuple[str, str, str], p2: tuple[str, str, str], tech: bool) -> dict[str, Any]:
        trainers = list(base_trainers)
        trainers.append(
            {"set": "A1", "number": "206", "name": "Red Card", "count": 2}
            if tech
            else {"set": "A1", "number": "207", "name": "Giovanni", "count": 2}
        )
        pokemon = [
            {"set": p1[0], "number": p1[1], "name": p1[2], "count": 2},
            {"set": p2[0], "number": p2[1], "name": p2[2], "count": 2},
        ]
        # 4 pokemon + 16 trainers = 20 cards
        return {"pokemon": pokemon, "trainer": trainers}

    archetypes = {
        "pikachu-ex": (
            "Pikachu ex",
            ("A1", "1", "Pikachu ex"),
            ("A1", "2", "Zapdos ex"),
        ),
        "charizard-ex": (
            "Charizard ex",
            ("A1", "3", "Charizard ex"),
            ("A1", "4", "Moltres ex"),
        ),
        "darkrai-ex": (
            "Darkrai ex",
            ("B1", "1", "Darkrai ex"),
            ("B1", "2", "Weavile ex"),
        ),
        "celebi-ex": (
            "Celebi ex",
            ("B1", "3", "Celebi ex"),
            ("B1", "4", "Exeggutor ex"),
        ),
    }

    tournament_dates = [
        ("t_smoke_1", "2026-10-05T12:00:00.000Z", 64),
        ("t_smoke_2", "2026-10-12T12:00:00.000Z", 128),
        ("t_smoke_3", "2026-10-19T12:00:00.000Z", 80),
        ("t_smoke_4", "2026-10-26T12:00:00.000Z", 160),
    ]

    tournaments: list[dict[str, Any]] = []
    standings: dict[str, list[dict[str, Any]]] = {}
    pairings: dict[str, list[dict[str, Any]]] = {}

    # Deterministic rock-paper-scissors strength order so LightGBM sees clean signal
    beats = {
        ("charizard-ex", "celebi-ex"),
        ("celebi-ex", "darkrai-ex"),
        ("darkrai-ex", "pikachu-ex"),
        ("pikachu-ex", "charizard-ex"),
    }

    arch_ids = list(archetypes.keys())
    for t_idx, (tid, iso_date, players) in enumerate(tournament_dates):
        tournaments.append(
            {
                "id": tid,
                "game": "POCKET",
                "name": f"Smoke Cup #{t_idx + 1}",
                "date": iso_date,
                "format": "STANDARD",
                "players": players,
                "organizerId": t_idx + 1,
            }
        )
        t_standings: list[dict[str, Any]] = []
        player_arch: dict[str, str] = {}
        placing = 1
        for arch_id in arch_ids:
            arch_name, p1_spec, p2_spec = archetypes[arch_id]
            for copy_idx in range(2):
                pid = f"{tid}_{arch_id}_{copy_idx}"
                player_arch[pid] = arch_id
                t_standings.append(
                    {
                        "player": pid,
                        "name": pid,
                        "placing": placing,
                        "record": {"wins": 3, "losses": 1, "ties": 0},
                        "deck": {"id": arch_id, "name": arch_name},
                        "decklist": _deck(p1_spec, p2_spec, tech=(copy_idx == 0)),
                    }
                )
                placing += 1
        standings[tid] = t_standings

        t_pairings: list[dict[str, Any]] = []
        pids = list(player_arch.keys())
        round_num = 1
        for i in range(len(pids)):
            for j in range(i + 1, len(pids)):
                p1, p2 = pids[i], pids[j]
                a1, a2 = player_arch[p1], player_arch[p2]
                if (a1, a2) in beats:
                    winner = p1
                elif (a2, a1) in beats:
                    winner = p2
                else:
                    winner = p1 if (i + j + t_idx) % 2 == 0 else p2
                t_pairings.append(
                    {
                        "round": round_num,
                        "phase": 2 if round_num == 1 else 1,
                        "table": 1,
                        "player1": p1,
                        "player2": p2,
                        "winner": winner,
                    }
                )
                round_num += 1
        pairings[tid] = t_pairings

    return (
        InMemoryCardSource(sets=sets, card_urls=card_urls, card_pages=card_pages),
        InMemoryTournamentSource(
            tournaments=tournaments,
            standings=standings,
            pairings=pairings,
        ),
    )


def build_synthetic_release_bundle(
    output_dir: Path,
    *,
    work_dir: Path | None = None,
    release_version: str = "smoke-v1",
) -> ReleaseManifest:
    """Run the complete Dagster + Pandera + dbt build + LightGBM pipeline on synthetic data."""
    card_source, tournament_source = _build_synthetic_sources()

    def _run_in(root: Path) -> ReleaseManifest:
        paths = PipelinePathsResource(
            data_dir=str(root / "data"),
            bronze_dir=str(root / "bronze"),
            staging_dir=str(root / "staging"),
            release_dir=str(output_dir),
            dbt_project_dir=str(DBT_PROJECT_DIR),
            dbt_target_dir=str(root / "dbt_target"),
            release_version=release_version,
        )
        result = materialize_release_pipeline(
            paths=paths,
            card_config=CardIngestionConfigResource(
                resume=False,
                incremental=False,
                concurrency=1,
            ),
            tournament_config=TournamentIngestionConfigResource(
                after="2026-09-01",
                before="2026-12-31",
            ),
            model_config=ModelTrainingConfigResource(
                min_card_entries=1,
                max_pokemon_cards=10,
                max_trainer_cards=10,
            ),
            card_source=card_source,
            tournament_source=tournament_source,
        )
        if not result.success or result.manifest_path is None:
            details = "; ".join(result.error_messages) or ", ".join(result.failed_steps)
            raise RuntimeError(f"Synthetic smoke pipeline failed: {details}")
        return verify_release_bundle(output_dir, require_model=True)

    if work_dir is not None:
        work_dir.mkdir(parents=True, exist_ok=True)
        return _run_in(work_dir)

    with tempfile.TemporaryDirectory(prefix="ptcg_smoke_") as tmp_dir:
        return _run_in(Path(tmp_dir))


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Build a verified synthetic Release bundle (Dagster + dbt build + LightGBM)."
    )
    parser.add_argument("--output-dir", required=True, help="Target directory for Release bundle")
    parser.add_argument(
        "--work-dir", default=None, help="Optional scratch directory for dbt/bronze"
    )
    parser.add_argument("--release-version", default="smoke-v1")
    args = parser.parse_args()

    manifest = build_synthetic_release_bundle(
        Path(args.output_dir),
        work_dir=Path(args.work_dir) if args.work_dir else None,
        release_version=args.release_version,
    )
    print(
        f"Verified synthetic Release bundle {manifest.release_version} -> {args.output_dir} "
        f"({manifest.dataset.eligible_tournaments} tournaments, "
        f"{manifest.dataset.total_matches} matches, {manifest.dataset.cards} cards)"
    )


if __name__ == "__main__":
    main()
