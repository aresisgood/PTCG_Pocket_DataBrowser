"""Deck-level and pairwise matchup feature extraction aligned to deduplicated Card granularity.

Covers:
- Element distribution & weakness exposure (including dual-type elements)
- EX & evolution chain structure (Basic / Stage 1 / Stage 2 & evolves_from support)
- HP, retreat cost, attack energy curve, and damage curve
- Trainer subtype breakdown (Supporter / Item / Tool / Stadium)
- Core Card and key Trainer copy counts (selected strictly on the training split)
- Pairwise element-vs-weakness and tempo/stat interaction features
"""

from __future__ import annotations

import json
import re
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import duckdb

ELEMENTS: tuple[str, ...] = (
    "Grass",
    "Fire",
    "Water",
    "Lightning",
    "Psychic",
    "Fighting",
    "Darkness",
    "Metal",
    "Dragon",
    "Fairy",
    "Colorless",
)

_ELEMENT_SET = frozenset(ELEMENTS)
_DAMAGE_NUM_RE = re.compile(r"(\d+)")

ELEMENT_LABELS_ZH: dict[str, str] = {
    "Grass": "草",
    "Fire": "火",
    "Water": "水",
    "Lightning": "雷",
    "Psychic": "超",
    "Fighting": "鬥",
    "Darkness": "惡",
    "Metal": "鋼",
    "Dragon": "龍",
    "Fairy": "妖",
    "Colorless": "無",
}

BASE_DECK_FEATURE_NAMES: tuple[str, ...] = (
    *(f"ele_{e}" for e in ELEMENTS),
    *(f"weak_{e}" for e in ELEMENTS),
    *(f"ex_weak_{e}" for e in ELEMENTS),
    "n_distinct_elements",
    "n_pokemon",
    "n_trainer",
    "n_supporter",
    "n_item",
    "n_tool",
    "n_stadium",
    "n_ex",
    "n_basic",
    "n_stage1",
    "n_stage2",
    "n_ability",
    "n_distinct_cards",
    "ex_ratio",
    "evolution_pokemon_ratio",
    "evolution_chain_support_ratio",
    "hp_total",
    "hp_avg",
    "hp_max",
    "hp_min",
    "retreat_avg",
    "retreat_max",
    "zero_retreat_ratio",
    "attack_cost_avg",
    "attack_cost_min_avg",
    "attack_cost_max",
    "low_cost_attacker_ratio",
    "high_cost_attacker_ratio",
    "damage_max_avg",
    "damage_peak",
    "high_damage_ratio",
    "variable_damage_ratio",
)

PAIR_INTERACTION_FEATURE_NAMES: tuple[str, ...] = (
    "interaction_a_hits_b_weakness",
    "interaction_b_hits_a_weakness",
    "interaction_weakness_net_advantage",
    "interaction_a_hits_b_ex_weakness",
    "interaction_b_hits_a_ex_weakness",
    "interaction_ex_weakness_net_advantage",
    "interaction_hp_diff",
    "interaction_damage_vs_opp_hp",
    "interaction_opp_damage_vs_hp",
    "interaction_damage_to_hp_advantage",
    "interaction_speed_advantage",
    "interaction_ex_diff",
)

# Pairs of directional interaction features that swap under (A, B) -> (B, A).
_INTERACTION_SWAP_PAIRS: dict[str, str] = {
    "interaction_a_hits_b_weakness": "interaction_b_hits_a_weakness",
    "interaction_b_hits_a_weakness": "interaction_a_hits_b_weakness",
    "interaction_a_hits_b_ex_weakness": "interaction_b_hits_a_ex_weakness",
    "interaction_b_hits_a_ex_weakness": "interaction_a_hits_b_ex_weakness",
    "interaction_damage_vs_opp_hp": "interaction_opp_damage_vs_hp",
    "interaction_opp_damage_vs_hp": "interaction_damage_vs_opp_hp",
}

_BASE_FEATURE_LABELS_ZH: dict[str, str] = {
    "n_distinct_elements": "屬性種類數",
    "n_pokemon": "寶可夢張數",
    "n_trainer": "訓練家張數",
    "n_supporter": "Supporter 張數",
    "n_item": "Item 張數",
    "n_tool": "Tool 張數",
    "n_stadium": "Stadium 張數",
    "n_ex": "EX 寶可夢張數",
    "n_basic": "Basic 寶可夢張數",
    "n_stage1": "Stage 1 寶可夢張數",
    "n_stage2": "Stage 2 寶可夢張數",
    "n_ability": "具特性寶可夢張數",
    "n_distinct_cards": "不重複 Card 種數",
    "ex_ratio": "EX 寶可夢佔比",
    "evolution_pokemon_ratio": "進化寶可夢佔比",
    "evolution_chain_support_ratio": "進化鏈完整度",
    "hp_total": "寶可夢總 HP",
    "hp_avg": "平均 HP",
    "hp_max": "最高 HP",
    "hp_min": "最低 HP",
    "retreat_avg": "平均撤退費用",
    "retreat_max": "最高撤退費用",
    "zero_retreat_ratio": "零撤退寶可夢佔比",
    "attack_cost_avg": "平均招式能量費用",
    "attack_cost_min_avg": "最快攻擊能量均值",
    "attack_cost_max": "最高招式能量費用",
    "low_cost_attacker_ratio": "低費（≤1能）攻擊手佔比",
    "high_cost_attacker_ratio": "高費（≥3能）攻擊手佔比",
    "damage_max_avg": "平均最高招式傷害",
    "damage_peak": "單張最高招式傷害",
    "high_damage_ratio": "高傷害（≥100）寶可夢佔比",
    "variable_damage_ratio": "浮動／倍率傷害招式佔比",
}


@dataclass(frozen=True, slots=True)
class CatalogCardMeta:
    """Deduplicated functional Card attributes needed for deck & matchup features."""

    card_id: str
    card_name: str
    card_type: str
    trainer_type: str
    element: str
    stage: str
    evolves_from: str
    hp: int | None
    weakness: str
    retreat_cost: int | None
    ability_name: str
    attacks_json: str
    is_ex: bool


def load_catalog_card_meta_duckdb(
    con: duckdb.DuckDBPyConnection,
) -> dict[str, CatalogCardMeta]:
    """Load deduplicated functional Card metadata from Gold DuckDB dim_card."""
    rows = con.execute(
        """
        SELECT
            card_id,
            card_name,
            card_type,
            COALESCE(trainer_type, '') AS trainer_type,
            COALESCE(element, '') AS element,
            COALESCE(stage, '') AS stage,
            COALESCE(evolves_from, '') AS evolves_from,
            hp,
            COALESCE(weakness, '') AS weakness,
            retreat_cost,
            COALESCE(ability_name, '') AS ability_name,
            COALESCE(attacks_json, '[]') AS attacks_json,
            COALESCE(is_ex, FALSE) AS is_ex
        FROM dim_card
        """
    ).fetchall()
    return {
        str(row[0]): CatalogCardMeta(
            card_id=str(row[0]),
            card_name=str(row[1]),
            card_type=str(row[2]),
            trainer_type=str(row[3]),
            element=str(row[4]),
            stage=str(row[5]),
            evolves_from=str(row[6]),
            hp=int(row[7]) if row[7] is not None else None,
            weakness=str(row[8]),
            retreat_cost=int(row[9]) if row[9] is not None else None,
            ability_name=str(row[10]),
            attacks_json=str(row[11]),
            is_ex=bool(row[12]),
        )
        for row in rows
    }


def _split_elements(raw_element: str) -> tuple[str, ...]:
    if not raw_element:
        return ()
    parts = [part.strip() for part in raw_element.split("/") if part.strip()]
    return tuple(part for part in parts if part in _ELEMENT_SET)


def _parse_attack_cost(raw_cost: Any) -> int:
    if not isinstance(raw_cost, list) or not raw_cost:
        return 0
    tokens = [str(sym).strip() for sym in raw_cost if str(sym).strip()]
    if not tokens:
        return 0
    if len(tokens) == 1 and tokens[0].lower() in {"0", "free", "none"}:
        return 0
    return len(tokens)


def _parse_attack_damage(raw_damage: Any) -> tuple[int, bool]:
    text = str(raw_damage or "").strip()
    if not text:
        return 0, False
    match = _DAMAGE_NUM_RE.search(text)
    base_damage = int(match.group(1)) if match else 0
    is_variable = any(ch in text for ch in ("+", "x", "×", "-"))
    return base_damage, is_variable


def parse_attacks_stats(attacks_json: str) -> tuple[float, float, float, float, bool]:
    """Return (min_cost, max_cost, avg_cost, max_damage, has_variable_damage) for a card."""
    if not attacks_json:
        return 0.0, 0.0, 0.0, 0.0, False
    try:
        attacks = json.loads(attacks_json)
    except (TypeError, ValueError):
        return 0.0, 0.0, 0.0, 0.0, False
    if not isinstance(attacks, list) or not attacks:
        return 0.0, 0.0, 0.0, 0.0, False

    costs: list[int] = []
    damages: list[int] = []
    has_variable = False
    for attack in attacks:
        if not isinstance(attack, dict):
            continue
        costs.append(_parse_attack_cost(attack.get("cost")))
        dmg, is_var = _parse_attack_damage(attack.get("damage"))
        damages.append(dmg)
        has_variable = has_variable or is_var

    if not costs:
        return 0.0, 0.0, 0.0, 0.0, False
    return (
        float(min(costs)),
        float(max(costs)),
        float(sum(costs) / len(costs)),
        float(max(damages) if damages else 0),
        has_variable,
    )


def select_core_cards(
    entry_decks: Mapping[str, Mapping[str, float]],
    catalog: Mapping[str, CatalogCardMeta],
    *,
    max_pokemon_cards: int = 24,
    max_trainer_cards: int = 16,
    min_entry_count: int = 1,
) -> tuple[str, ...]:
    """Select top core Pokemon Cards and key Trainer Cards strictly from training decks."""
    pokemon_doc_freq: Counter[str] = Counter()
    trainer_doc_freq: Counter[str] = Counter()
    for deck in entry_decks.values():
        for card_id, count in deck.items():
            if count <= 0:
                continue
            meta = catalog.get(card_id)
            if meta is None:
                continue
            if meta.card_type == "trainer":
                trainer_doc_freq[card_id] += 1
            else:
                pokemon_doc_freq[card_id] += 1

    top_pokemon = [
        card_id
        for card_id, freq in sorted(
            pokemon_doc_freq.items(),
            key=lambda kv: (-kv[1], kv[0]),
        )
        if freq >= min_entry_count
    ][:max_pokemon_cards]
    top_trainers = [
        card_id
        for card_id, freq in sorted(
            trainer_doc_freq.items(),
            key=lambda kv: (-kv[1], kv[0]),
        )
        if freq >= min_entry_count
    ][:max_trainer_cards]
    return tuple([*top_pokemon, *top_trainers])


def deck_feature_names(selected_card_ids: Sequence[str] = ()) -> tuple[str, ...]:
    """Return the exact ordered single-deck feature schema."""
    return (
        *BASE_DECK_FEATURE_NAMES,
        *(f"card_{card_id}" for card_id in selected_card_ids),
    )


def build_pair_feature_names(selected_card_ids: Sequence[str] = ()) -> tuple[str, ...]:
    """Return the exact ordered pairwise feature schema for (Deck A, Deck B)."""
    single = deck_feature_names(selected_card_ids)
    return (
        *(f"a_{name}" for name in single),
        *(f"b_{name}" for name in single),
        *PAIR_INTERACTION_FEATURE_NAMES,
    )


def build_pair_swap_indices(selected_card_ids: Sequence[str] = ()) -> tuple[int, ...]:
    """Return index mapping i -> j such that feature j in (B, A) mirrors feature i in (A, B)."""
    names = build_pair_feature_names(selected_card_ids)
    idx_by_name = {name: i for i, name in enumerate(names)}
    swap: list[int] = []
    for name in names:
        if name.startswith("a_"):
            swap.append(idx_by_name["b_" + name[2:]])
        elif name.startswith("b_"):
            swap.append(idx_by_name["a_" + name[2:]])
        elif name in _INTERACTION_SWAP_PAIRS:
            swap.append(idx_by_name[_INTERACTION_SWAP_PAIRS[name]])
        else:
            # Antisymmetric net/diff interaction feature negates in place under swap.
            swap.append(idx_by_name[name])
    return tuple(swap)


def extract_deck_features(
    card_counts: Mapping[str, float],
    catalog: Mapping[str, CatalogCardMeta],
    selected_card_ids: Sequence[str] = (),
) -> dict[str, float]:
    """Extract a named single-deck feature dict from Card-aligned counts."""
    names = deck_feature_names(selected_card_ids)
    f: dict[str, float] = {name: 0.0 for name in names}
    selected_set = set(selected_card_ids)

    hp_sum = 0.0
    hp_max = 0.0
    hp_min = float("inf")
    retreat_sum = 0.0
    retreat_max = 0.0
    zero_retreat_count = 0.0
    cost_avg_sum = 0.0
    cost_min_sum = 0.0
    cost_max_peak = 0.0
    low_cost_count = 0.0
    high_cost_count = 0.0
    dmg_max_sum = 0.0
    dmg_peak = 0.0
    high_dmg_count = 0.0
    var_dmg_count = 0.0
    pokemon_with_attacks = 0.0
    non_colorless_elements: set[str] = set()

    present_pokemon_names: set[str] = set()
    evolution_cards: list[tuple[str, float]] = []

    for card_id, raw_count in card_counts.items():
        count = float(raw_count)
        if count <= 0.0:
            continue
        f["n_distinct_cards"] += 1.0
        if card_id in selected_set:
            f[f"card_{card_id}"] += count

        meta = catalog.get(card_id)
        if meta is None:
            continue

        if meta.card_type == "trainer":
            f["n_trainer"] += count
            ttype = meta.trainer_type.strip().lower()
            if ttype == "supporter":
                f["n_supporter"] += count
            elif ttype == "item":
                f["n_item"] += count
            elif "tool" in ttype:
                f["n_tool"] += count
            elif ttype == "stadium":
                f["n_stadium"] += count
            continue

        # Pokemon card
        f["n_pokemon"] += count
        present_pokemon_names.add(meta.card_name.strip().lower())

        elements = _split_elements(meta.element)
        if elements:
            share_per_element = count / len(elements)
            for ele in elements:
                f[f"ele_{ele}"] += share_per_element
                if ele != "Colorless":
                    non_colorless_elements.add(ele)

        weakness = meta.weakness.strip()
        if weakness in _ELEMENT_SET:
            f[f"weak_{weakness}"] += count
            if meta.is_ex:
                f[f"ex_weak_{weakness}"] += count

        if meta.is_ex:
            f["n_ex"] += count

        stage_norm = meta.stage.strip().lower()
        if stage_norm == "basic":
            f["n_basic"] += count
        elif stage_norm == "stage 1":
            f["n_stage1"] += count
            evolution_cards.append((meta.evolves_from.strip().lower(), count))
        elif stage_norm == "stage 2":
            f["n_stage2"] += count
            evolution_cards.append((meta.evolves_from.strip().lower(), count))

        if meta.ability_name.strip():
            f["n_ability"] += count

        if meta.hp is not None and meta.hp > 0:
            hp_val = float(meta.hp)
            hp_sum += hp_val * count
            if hp_val > hp_max:
                hp_max = hp_val
            if hp_val < hp_min:
                hp_min = hp_val

        retreat_val = float(meta.retreat_cost) if meta.retreat_cost is not None else 0.0
        retreat_sum += retreat_val * count
        if retreat_val > retreat_max:
            retreat_max = retreat_val
        if retreat_val == 0.0:
            zero_retreat_count += count

        min_cost, max_cost, avg_cost, max_dmg, has_var = parse_attacks_stats(meta.attacks_json)
        if max_cost > 0.0 or max_dmg > 0.0 or has_var:
            pokemon_with_attacks += count
            cost_avg_sum += avg_cost * count
            cost_min_sum += min_cost * count
            if max_cost > cost_max_peak:
                cost_max_peak = max_cost
            if min_cost <= 1.0:
                low_cost_count += count
            if max_cost >= 3.0:
                high_cost_count += count
            dmg_max_sum += max_dmg * count
            if max_dmg > dmg_peak:
                dmg_peak = max_dmg
            if max_dmg >= 100.0:
                high_dmg_count += count
            if has_var:
                var_dmg_count += count

    n_pokemon = f["n_pokemon"]
    f["n_distinct_elements"] = float(len(non_colorless_elements))
    if n_pokemon > 0.0:
        f["ex_ratio"] = f["n_ex"] / n_pokemon
        f["evolution_pokemon_ratio"] = (f["n_stage1"] + f["n_stage2"]) / n_pokemon
        f["hp_total"] = hp_sum
        f["hp_avg"] = hp_sum / n_pokemon
        f["hp_max"] = hp_max
        f["hp_min"] = hp_min if hp_min != float("inf") else 0.0
        f["retreat_avg"] = retreat_sum / n_pokemon
        f["retreat_max"] = retreat_max
        f["zero_retreat_ratio"] = zero_retreat_count / n_pokemon

    evo_total = sum(cnt for _pre, cnt in evolution_cards)
    if evo_total > 0.0:
        supported = sum(
            cnt
            for pre_name, cnt in evolution_cards
            if pre_name and pre_name in present_pokemon_names
        )
        f["evolution_chain_support_ratio"] = supported / evo_total

    if pokemon_with_attacks > 0.0:
        f["attack_cost_avg"] = cost_avg_sum / pokemon_with_attacks
        f["attack_cost_min_avg"] = cost_min_sum / pokemon_with_attacks
        f["attack_cost_max"] = cost_max_peak
        f["low_cost_attacker_ratio"] = low_cost_count / pokemon_with_attacks
        f["high_cost_attacker_ratio"] = high_cost_count / pokemon_with_attacks
        f["damage_max_avg"] = dmg_max_sum / pokemon_with_attacks
        f["damage_peak"] = dmg_peak
        f["high_damage_ratio"] = high_dmg_count / pokemon_with_attacks
        f["variable_damage_ratio"] = var_dmg_count / pokemon_with_attacks

    return f


def compute_pair_interactions(
    feat_a: Mapping[str, float],
    feat_b: Mapping[str, float],
) -> tuple[float, ...]:
    """Compute directional and antisymmetric pairwise interaction features for (A, B)."""
    n_poke_a = max(feat_a["n_pokemon"], 1.0)
    n_poke_b = max(feat_b["n_pokemon"], 1.0)
    n_ex_a = feat_a["n_ex"]
    n_ex_b = feat_b["n_ex"]

    a_hits_b_weak = 0.0
    b_hits_a_weak = 0.0
    a_hits_b_ex_weak = 0.0
    b_hits_a_ex_weak = 0.0

    for ele in ELEMENTS:
        a_ele_share = feat_a[f"ele_{ele}"] / n_poke_a
        b_ele_share = feat_b[f"ele_{ele}"] / n_poke_b
        b_weak_share = feat_b[f"weak_{ele}"] / n_poke_b
        a_weak_share = feat_a[f"weak_{ele}"] / n_poke_a

        a_hits_b_weak += a_ele_share * b_weak_share
        b_hits_a_weak += b_ele_share * a_weak_share

        if n_ex_b > 0.0:
            a_hits_b_ex_weak += a_ele_share * (feat_b[f"ex_weak_{ele}"] / n_ex_b)
        if n_ex_a > 0.0:
            b_hits_a_ex_weak += b_ele_share * (feat_a[f"ex_weak_{ele}"] / n_ex_a)

    weak_net = a_hits_b_weak - b_hits_a_weak
    ex_weak_net = a_hits_b_ex_weak - b_hits_a_ex_weak
    hp_diff = feat_a["hp_avg"] - feat_b["hp_avg"]

    dmg_vs_opp_hp = feat_a["damage_max_avg"] / feat_b["hp_avg"] if feat_b["hp_avg"] > 0.0 else 0.0
    opp_dmg_vs_hp = feat_b["damage_max_avg"] / feat_a["hp_avg"] if feat_a["hp_avg"] > 0.0 else 0.0
    dmg_to_hp_adv = dmg_vs_opp_hp - opp_dmg_vs_hp

    speed_adv = feat_b["attack_cost_min_avg"] - feat_a["attack_cost_min_avg"]
    ex_diff = feat_a["n_ex"] - feat_b["n_ex"]

    return (
        a_hits_b_weak,
        b_hits_a_weak,
        weak_net,
        a_hits_b_ex_weak,
        b_hits_a_ex_weak,
        ex_weak_net,
        hp_diff,
        dmg_vs_opp_hp,
        opp_dmg_vs_hp,
        dmg_to_hp_adv,
        speed_adv,
        ex_diff,
    )


def build_pair_feature_vector(
    feat_a: Mapping[str, float],
    feat_b: Mapping[str, float],
    selected_card_ids: Sequence[str] = (),
) -> list[float]:
    """Assemble the full pairwise feature vector aligned with build_pair_feature_names."""
    single_names = deck_feature_names(selected_card_ids)
    vec_a = [float(feat_a[name]) for name in single_names]
    vec_b = [float(feat_b[name]) for name in single_names]
    interactions = list(compute_pair_interactions(feat_a, feat_b))
    return [*vec_a, *vec_b, *interactions]


def describe_shap_group(
    raw_feature_name: str,
    selected_card_names: Mapping[str, str],
) -> tuple[str, str]:
    """Map a raw pairwise feature name to (group_key, human_readable_zh_label)."""
    if raw_feature_name in {
        "interaction_a_hits_b_weakness",
        "interaction_b_hits_a_weakness",
        "interaction_weakness_net_advantage",
    }:
        return "group_weakness_interaction", "屬性弱點相剋交互"
    if raw_feature_name in {
        "interaction_a_hits_b_ex_weakness",
        "interaction_b_hits_a_ex_weakness",
        "interaction_ex_weakness_net_advantage",
    }:
        return "group_ex_weakness_interaction", "EX 屬性弱點相剋交互"
    if raw_feature_name in {
        "interaction_damage_vs_opp_hp",
        "interaction_opp_damage_vs_hp",
        "interaction_damage_to_hp_advantage",
    }:
        return "group_damage_vs_hp", "攻防交換比（傷害／對手 HP）"
    if raw_feature_name == "interaction_hp_diff":
        return "interaction_hp_diff", "雙方平均 HP 差距"
    if raw_feature_name == "interaction_speed_advantage":
        return "interaction_speed_advantage", "啟動速度差（最快攻擊能量）"
    if raw_feature_name == "interaction_ex_diff":
        return "interaction_ex_diff", "雙方 EX 張數差距"

    side_prefix = ""
    base_name = raw_feature_name
    if raw_feature_name.startswith("a_"):
        side_prefix = "我方"
        base_name = raw_feature_name[2:]
    elif raw_feature_name.startswith("b_"):
        side_prefix = "對手"
        base_name = raw_feature_name[2:]

    if base_name.startswith("card_"):
        card_id = base_name[5:]
        card_label = selected_card_names.get(card_id, card_id)
        return raw_feature_name, f"{side_prefix}核心卡：{card_label}"
    if base_name.startswith("ele_"):
        ele = base_name[4:]
        return raw_feature_name, f"{side_prefix}{ELEMENT_LABELS_ZH.get(ele, ele)}屬性張數"
    if base_name.startswith("ex_weak_"):
        ele = base_name[8:]
        return raw_feature_name, f"{side_prefix}EX 弱{ELEMENT_LABELS_ZH.get(ele, ele)}張數"
    if base_name.startswith("weak_"):
        ele = base_name[5:]
        return raw_feature_name, f"{side_prefix}弱{ELEMENT_LABELS_ZH.get(ele, ele)}張數"

    zh_base = _BASE_FEATURE_LABELS_ZH.get(base_name, base_name)
    return raw_feature_name, f"{side_prefix}{zh_base}"
