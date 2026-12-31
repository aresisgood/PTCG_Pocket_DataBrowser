"""Symmetric LightGBM matchup model, SHAP attribution, and versioned artifact contract."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import duckdb
import joblib
import lightgbm as lgb
import numpy as np
import shap
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score, brier_score_loss, log_loss, roc_auc_score
from sklearn.pipeline import Pipeline, make_pipeline
from sklearn.preprocessing import StandardScaler

from project_config import GOLD_DUCKDB, GOLD_MODEL_PATH

from .matchup_features import (
    CatalogCardMeta,
    build_pair_feature_names,
    build_pair_feature_vector,
    build_pair_swap_indices,
    deck_feature_names,
    describe_shap_group,
    extract_deck_features,
    load_catalog_card_meta_duckdb,
    select_core_cards,
)
from .matchup_matrix import DEFAULT_MATCHUP_PRIOR_STRENGTH, empirical_bayes_win_rate
from .model_types import (
    BenchmarkMethodMetrics,
    MatchupModelMetadata,
    MlMetaPrediction,
    ModelArtifactError,
    ModelTrainingPeriod,
    ShapAttribution,
    TimeSplitBenchmarkReport,
)

MATCHUP_MODEL_ARTIFACT_VERSION = 2
MATCHUP_MODEL_TYPE = "symmetric_lightgbm"


@dataclass(frozen=True, slots=True)
class MatchupRecord:
    """Single decisive non-bye match between two Tournament Entries with Submitted Decklists."""

    match_id: str
    tournament_id: str
    tournament_date: date
    entry_a_id: str
    entry_b_id: str
    archetype_a_id: str
    archetype_b_id: str
    a_won: bool


def _extract_positive_shap_matrix(raw_values: Any) -> np.ndarray:
    """Normalize TreeExplainer outputs across shap versions to (n_samples, n_features)."""
    if isinstance(raw_values, list):
        arr = np.asarray(raw_values[-1], dtype=np.float64)
    else:
        arr = np.asarray(raw_values, dtype=np.float64)
    if arr.ndim == 3:
        # Shape (n_samples, n_features, 2) -> positive class slice
        arr = arr[:, :, -1]
    if arr.ndim == 1:
        arr = arr.reshape(1, -1)
    return arr


def _default_lgbm_params(n_rows: int, random_state: int) -> dict[str, Any]:
    min_child = max(2, min(20, n_rows // 15))
    return {
        "objective": "binary",
        "n_estimators": 120,
        "learning_rate": 0.05,
        "num_leaves": 15,
        "min_child_samples": min_child,
        "subsample_for_bin": 50000,
        "colsample_bytree": 0.9,
        "subsample": 0.9,
        "subsample_freq": 1,
        "reg_lambda": 1.0,
        "random_state": random_state,
        "verbosity": -1,
        "n_jobs": 1,
    }


class SymmetricLightGBMModel:
    """Versioned symmetric LightGBM predictor with TreeExplainer SHAP attributions."""

    def __init__(
        self,
        *,
        estimator: Any,
        selected_card_ids: Sequence[str],
        selected_card_names: Mapping[str, str],
        metadata: MatchupModelMetadata,
    ) -> None:
        self._estimator = estimator
        self._selected_card_ids = tuple(selected_card_ids)
        self._selected_card_names = dict(selected_card_names)
        self._pair_feature_names = build_pair_feature_names(self._selected_card_ids)
        self._deck_feature_names = deck_feature_names(self._selected_card_ids)
        self._swap_indices = build_pair_swap_indices(self._selected_card_ids)
        self._metadata = metadata
        self._explainer: Any = None

    @property
    def metadata(self) -> MatchupModelMetadata:
        return self._metadata

    @property
    def selected_card_ids(self) -> tuple[str, ...]:
        return self._selected_card_ids

    @property
    def feature_schema(self) -> tuple[str, ...]:
        return self._pair_feature_names

    def _get_explainer(self) -> Any:
        if self._explainer is None:
            self._explainer = shap.TreeExplainer(self._estimator)
        return self._explainer

    def _predict_symmetric_probs_batch(
        self,
        x_ab: np.ndarray,
        x_ba: np.ndarray,
    ) -> np.ndarray:
        p_ab = np.asarray(self._estimator.predict_proba(x_ab)[:, 1], dtype=np.float64)
        p_ba = np.asarray(self._estimator.predict_proba(x_ba)[:, 1], dtype=np.float64)
        # Mathematically equivalent to 0.5 * (p_ab + 1 - p_ba), strictly antisymmetric in float.
        sym = 0.5 + 0.5 * (p_ab - p_ba)
        return np.clip(sym, 0.0, 1.0)

    def _make_pair_matrices(
        self,
        feat_a: Mapping[str, float],
        feat_b: Mapping[str, float],
    ) -> tuple[np.ndarray, np.ndarray]:
        x_ab = np.asarray(
            [build_pair_feature_vector(feat_a, feat_b, self._selected_card_ids)],
            dtype=np.float64,
        )
        x_ba = np.asarray(
            [build_pair_feature_vector(feat_b, feat_a, self._selected_card_ids)],
            dtype=np.float64,
        )
        return x_ab, x_ba

    def win_prob_from_features(
        self,
        feat_a: Mapping[str, float],
        feat_b: Mapping[str, float],
    ) -> float:
        """Compute strictly antisymmetric P(A beats B) from pre-extracted deck features."""
        x_ab, x_ba = self._make_pair_matrices(feat_a, feat_b)
        return float(self._predict_symmetric_probs_batch(x_ab, x_ba)[0])

    def predict_pair_probs_from_features(
        self,
        feature_pairs: Sequence[tuple[Mapping[str, float], Mapping[str, float]]],
    ) -> np.ndarray:
        """Compute strictly antisymmetric win probabilities for a batch of feature pairs."""
        if not feature_pairs:
            return np.asarray([], dtype=np.float64)
        x_ab = np.asarray(
            [
                build_pair_feature_vector(fa, fb, self._selected_card_ids)
                for fa, fb in feature_pairs
            ],
            dtype=np.float64,
        )
        x_ba = np.asarray(
            [
                build_pair_feature_vector(fb, fa, self._selected_card_ids)
                for fa, fb in feature_pairs
            ],
            dtype=np.float64,
        )
        return self._predict_symmetric_probs_batch(x_ab, x_ba)

    def with_benchmark(self, benchmark: TimeSplitBenchmarkReport) -> SymmetricLightGBMModel:
        """Return a shallow copy of this model with an attached TimeSplitBenchmarkReport."""
        updated_metadata = MatchupModelMetadata(
            artifact_version=self._metadata.artifact_version,
            model_type=self._metadata.model_type,
            trained_at=self._metadata.trained_at,
            training_period=self._metadata.training_period,
            feature_count=self._metadata.feature_count,
            selected_card_count=self._metadata.selected_card_count,
            benchmark=benchmark,
        )
        return SymmetricLightGBMModel(
            estimator=self._estimator,
            selected_card_ids=self._selected_card_ids,
            selected_card_names=self._selected_card_names,
            metadata=updated_metadata,
        )

    def win_prob(
        self,
        deck_a_counts: Mapping[str, float],
        deck_b_counts: Mapping[str, float],
        catalog: Mapping[str, CatalogCardMeta],
    ) -> float:
        """Compute strictly antisymmetric P(Deck A beats Deck B) using Card-aligned counts."""
        feat_a = extract_deck_features(deck_a_counts, catalog, self._selected_card_ids)
        feat_b = extract_deck_features(deck_b_counts, catalog, self._selected_card_ids)
        return self.win_prob_from_features(feat_a, feat_b)

    def _symmetric_shap_rows(
        self,
        x_ab: np.ndarray,
        x_ba: np.ndarray,
    ) -> np.ndarray:
        explainer = self._get_explainer()
        n = x_ab.shape[0]
        combined = np.vstack([x_ab, x_ba])
        explanation = explainer(combined)
        shap_all = _extract_positive_shap_matrix(explanation.values)
        shap_ab = shap_all[:n]
        shap_ba = shap_all[n:]
        swapped_ba = shap_ba[:, list(self._swap_indices)]
        return 0.5 * (shap_ab - swapped_ba)

    def _group_shap_vector(
        self,
        sym_shap_vec: np.ndarray,
        reference_x: np.ndarray | None = None,
        *,
        top_k: int = 10,
    ) -> tuple[ShapAttribution, ...]:
        grouped_values: dict[str, float] = defaultdict(float)
        grouped_labels: dict[str, str] = {}
        grouped_raw_val: dict[str, float | None] = {}

        for idx, feat_name in enumerate(self._pair_feature_names):
            val = float(sym_shap_vec[idx])
            if abs(val) < 1e-9:
                continue
            group_key, label = describe_shap_group(feat_name, self._selected_card_names)
            grouped_values[group_key] += val
            grouped_labels[group_key] = label
            if reference_x is not None and group_key == feat_name:
                grouped_raw_val[group_key] = float(reference_x[idx])
            else:
                grouped_raw_val.setdefault(group_key, None)

        ranked = sorted(
            grouped_values.items(),
            key=lambda kv: (-abs(kv[1]), kv[0]),
        )[:top_k]

        return tuple(
            ShapAttribution(
                feature_key=key,
                label=grouped_labels[key],
                shap_value=val,
                direction="positive" if val >= 0.0 else "negative",
                feature_value=grouped_raw_val.get(key),
            )
            for key, val in ranked
            if abs(val) >= 1e-9
        )

    def explain_pair(
        self,
        deck_a_counts: Mapping[str, float],
        deck_b_counts: Mapping[str, float],
        catalog: Mapping[str, CatalogCardMeta],
        *,
        top_k: int = 10,
    ) -> tuple[float, tuple[ShapAttribution, ...]]:
        """Predict symmetric P(A beats B) and return grouped Top-K SHAP feature attributions."""
        feat_a = extract_deck_features(deck_a_counts, catalog, self._selected_card_ids)
        feat_b = extract_deck_features(deck_b_counts, catalog, self._selected_card_ids)
        x_ab, x_ba = self._make_pair_matrices(feat_a, feat_b)
        prob = float(self._predict_symmetric_probs_batch(x_ab, x_ba)[0])
        sym_shap = self._symmetric_shap_rows(x_ab, x_ba)[0]
        attributions = self._group_shap_vector(sym_shap, x_ab[0], top_k=top_k)
        return prob, attributions

    def predict_against_meta(
        self,
        deck_counts: Mapping[str, float],
        opponent_decks: Mapping[str, Mapping[str, float]],
        opponent_shares: Mapping[str, float],
        catalog: Mapping[str, CatalogCardMeta],
        *,
        top_k_shap: int = 10,
    ) -> MlMetaPrediction | None:
        """Predict Meta-share weighted win rate and weighted Top-K SHAP attributions."""
        opponents: list[tuple[str, float]] = [
            (opp_id, float(share))
            for opp_id, share in sorted(opponent_shares.items())
            if share > 0.0 and opp_id in opponent_decks and opponent_decks[opp_id]
        ]
        if not opponents:
            return None

        feat_a = extract_deck_features(deck_counts, catalog, self._selected_card_ids)
        rows_ab: list[list[float]] = []
        rows_ba: list[list[float]] = []
        weights: list[float] = []

        for opp_id, share in opponents:
            feat_b = extract_deck_features(opponent_decks[opp_id], catalog, self._selected_card_ids)
            rows_ab.append(build_pair_feature_vector(feat_a, feat_b, self._selected_card_ids))
            rows_ba.append(build_pair_feature_vector(feat_b, feat_a, self._selected_card_ids))
            weights.append(share)

        x_ab = np.asarray(rows_ab, dtype=np.float64)
        x_ba = np.asarray(rows_ba, dtype=np.float64)
        w = np.asarray(weights, dtype=np.float64)
        w_sum = float(w.sum())
        if w_sum <= 0.0:
            return None
        w_norm = w / w_sum

        probs = self._predict_symmetric_probs_batch(x_ab, x_ba)
        weighted_win_rate = float(np.dot(w_norm, probs))

        sym_shap_matrix = self._symmetric_shap_rows(x_ab, x_ba)
        weighted_shap = np.average(sym_shap_matrix, axis=0, weights=w_norm)
        attributions = self._group_shap_vector(weighted_shap, top_k=top_k_shap)

        total_share = sum(float(s) for s in opponent_shares.values() if s > 0.0)
        coverage = (w_sum / total_share) if total_share > 0.0 else 0.0

        return MlMetaPrediction(
            win_rate=weighted_win_rate,
            shap_attributions=attributions,
            opponents_evaluated=len(opponents),
            meta_coverage=min(1.0, max(0.0, coverage)),
            model_metadata=self._metadata,
        )

    def save(self, path: Path | str) -> None:
        """Atomically persist the versioned model artifact with schema and evaluation metadata."""
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        payload: dict[str, Any] = {
            "artifact_version": MATCHUP_MODEL_ARTIFACT_VERSION,
            "model_type": MATCHUP_MODEL_TYPE,
            "trained_at": self._metadata.trained_at,
            "feature_schema": list(self._pair_feature_names),
            "deck_feature_names": list(self._deck_feature_names),
            "selected_card_ids": list(self._selected_card_ids),
            "selected_card_names": dict(self._selected_card_names),
            "training_period": self._metadata.training_period.to_dict(),
            "evaluation_metrics": (
                self._metadata.benchmark.to_dict() if self._metadata.benchmark is not None else None
            ),
            "estimator": self._estimator,
        }
        tmp_path = target.with_suffix(target.suffix + ".tmp")
        try:
            joblib.dump(payload, tmp_path)
            tmp_path.replace(target)
        finally:
            if tmp_path.exists():
                tmp_path.unlink(missing_ok=True)

    @classmethod
    def load(cls, path: Path | str) -> SymmetricLightGBMModel:
        """Load and strictly validate a versioned symmetric LightGBM artifact."""
        resolved = Path(path)
        try:
            blob = joblib.load(resolved)
        except Exception as exc:
            raise ModelArtifactError(f"invalid model artifact {resolved}: {exc}") from exc

        if not isinstance(blob, dict):
            raise ModelArtifactError(f"invalid model artifact {resolved}: root must be dict")

        version = blob.get("artifact_version")
        if type(version) is not int or version != MATCHUP_MODEL_ARTIFACT_VERSION:
            raise ModelArtifactError(f"unsupported model artifact version {version}")

        model_type = blob.get("model_type")
        if model_type != MATCHUP_MODEL_TYPE:
            raise ModelArtifactError(f"unsupported model type {model_type!r}")

        selected_card_ids = blob.get("selected_card_ids")
        if (
            not isinstance(selected_card_ids, list)
            or any(not isinstance(cid, str) or not cid for cid in selected_card_ids)
            or len(set(selected_card_ids)) != len(selected_card_ids)
        ):
            raise ModelArtifactError("invalid selected_card_ids in model artifact")

        expected_schema = list(build_pair_feature_names(selected_card_ids))
        if blob.get("feature_schema") != expected_schema:
            raise ModelArtifactError("incompatible feature schema in model artifact")

        selected_card_names = blob.get("selected_card_names")
        if not isinstance(selected_card_names, dict) or any(
            not isinstance(k, str) or not isinstance(v, str)
            for k, v in selected_card_names.items()
        ):
            raise ModelArtifactError("invalid selected_card_names in model artifact")

        raw_period = blob.get("training_period")
        if raw_period is None:
            raise ModelArtifactError("missing training_period in model artifact")
        try:
            training_period = ModelTrainingPeriod.from_dict(raw_period)
        except (KeyError, TypeError, ValueError) as exc:
            raise ModelArtifactError(f"invalid training_period in model artifact: {exc}") from exc

        raw_eval = blob.get("evaluation_metrics")
        if raw_eval is None:
            raise ModelArtifactError("missing evaluation_metrics in model artifact")
        try:
            benchmark = TimeSplitBenchmarkReport.from_dict(raw_eval)
        except (KeyError, TypeError, ValueError) as exc:
            raise ModelArtifactError(
                f"invalid evaluation_metrics in model artifact: {exc}"
            ) from exc

        trained_at = blob.get("trained_at")
        if not isinstance(trained_at, str):
            raise ModelArtifactError("missing trained_at in model artifact")

        estimator = blob.get("estimator")
        if not callable(getattr(estimator, "predict_proba", None)):
            raise ModelArtifactError("invalid estimator in model artifact")
        n_features_in = getattr(estimator, "n_features_in_", None)
        if n_features_in != len(expected_schema):
            raise ModelArtifactError(
                f"incompatible estimator feature dimension: expected {len(expected_schema)}, "
                f"got {n_features_in}"
            )

        try:
            metadata = MatchupModelMetadata(
                artifact_version=MATCHUP_MODEL_ARTIFACT_VERSION,
                model_type=MATCHUP_MODEL_TYPE,
                trained_at=trained_at,
                training_period=training_period,
                feature_count=len(expected_schema),
                selected_card_count=len(selected_card_ids),
                benchmark=benchmark,
            )
        except ValueError as exc:
            raise ModelArtifactError(f"invalid model metadata: {exc}") from exc

        return cls(
            estimator=estimator,
            selected_card_ids=selected_card_ids,
            selected_card_names=selected_card_names,
            metadata=metadata,
        )


def _filter_valid_matches(
    matches: Sequence[MatchupRecord],
    entry_decks: Mapping[str, Mapping[str, float]],
) -> list[MatchupRecord]:
    return [
        m
        for m in matches
        if m.entry_a_id in entry_decks
        and m.entry_b_id in entry_decks
        and entry_decks[m.entry_a_id]
        and entry_decks[m.entry_b_id]
    ]


def train_symmetric_lightgbm(
    matches: Sequence[MatchupRecord],
    entry_decks: Mapping[str, Mapping[str, float]],
    catalog: Mapping[str, CatalogCardMeta],
    *,
    max_pokemon_cards: int = 24,
    max_trainer_cards: int = 16,
    min_card_entries: int = 1,
    random_state: int = 42,
    lgbm_params: Mapping[str, Any] | None = None,
    benchmark: TimeSplitBenchmarkReport | None = None,
) -> SymmetricLightGBMModel:
    """Train a symmetric LightGBM matchup model on Submitted Decklists with bidirectional data."""
    valid_matches = _filter_valid_matches(matches, entry_decks)
    if not valid_matches:
        raise ValueError("no valid matches with both Submitted Decklists available for training")

    used_entry_ids = {m.entry_a_id for m in valid_matches} | {m.entry_b_id for m in valid_matches}
    train_decks = {eid: entry_decks[eid] for eid in used_entry_ids}
    selected_card_ids = select_core_cards(
        train_decks,
        catalog,
        max_pokemon_cards=max_pokemon_cards,
        max_trainer_cards=max_trainer_cards,
        min_entry_count=min_card_entries,
    )
    selected_card_names = {
        cid: catalog[cid].card_name for cid in selected_card_ids if cid in catalog
    }

    deck_feats = {
        eid: extract_deck_features(train_decks[eid], catalog, selected_card_ids)
        for eid in used_entry_ids
    }

    x_rows: list[list[float]] = []
    y_rows: list[int] = []
    for match in valid_matches:
        fa = deck_feats[match.entry_a_id]
        fb = deck_feats[match.entry_b_id]
        label = 1 if match.a_won else 0
        x_rows.append(build_pair_feature_vector(fa, fb, selected_card_ids))
        y_rows.append(label)
        x_rows.append(build_pair_feature_vector(fb, fa, selected_card_ids))
        y_rows.append(1 - label)

    x_train = np.asarray(x_rows, dtype=np.float64)
    y_train = np.asarray(y_rows, dtype=np.int32)

    params = _default_lgbm_params(len(y_train), random_state)
    if lgbm_params:
        params.update(lgbm_params)

    estimator = lgb.LGBMClassifier(**params)
    estimator.fit(x_train, y_train)

    dates = [m.tournament_date for m in valid_matches]
    tournaments = {m.tournament_id for m in valid_matches}
    period = ModelTrainingPeriod(
        start_date=min(dates).isoformat(),
        end_date=max(dates).isoformat(),
        tournaments=len(tournaments),
        matches=len(valid_matches),
    )
    metadata = MatchupModelMetadata(
        artifact_version=MATCHUP_MODEL_ARTIFACT_VERSION,
        model_type=MATCHUP_MODEL_TYPE,
        trained_at=datetime.now(UTC).isoformat(),
        training_period=period,
        feature_count=len(build_pair_feature_names(selected_card_ids)),
        selected_card_count=len(selected_card_ids),
        benchmark=benchmark,
    )
    return SymmetricLightGBMModel(
        estimator=estimator,
        selected_card_ids=selected_card_ids,
        selected_card_names=selected_card_names,
        metadata=metadata,
    )


def time_based_split(
    matches: Sequence[MatchupRecord],
    *,
    test_fraction: float = 0.2,
    split_date: date | str | None = None,
) -> tuple[list[MatchupRecord], list[MatchupRecord]]:
    """Strictly split matches by tournament_date with zero cross-tournament leakage."""
    if not matches:
        raise ValueError("cannot split an empty match sequence")
    if not 0.0 < test_fraction < 1.0:
        raise ValueError("test_fraction must be strictly between 0 and 1")

    counts_by_date: dict[date, int] = defaultdict(int)
    for match in matches:
        counts_by_date[match.tournament_date] += 1
    unique_dates = sorted(counts_by_date)
    if len(unique_dates) < 2:
        raise ValueError("Time-based Split requires at least 2 distinct tournament dates")

    if split_date is not None:
        cutoff = date.fromisoformat(split_date) if isinstance(split_date, str) else split_date
        train = [m for m in matches if m.tournament_date < cutoff]
        test = [m for m in matches if m.tournament_date >= cutoff]
        if not train or not test:
            raise ValueError(
                f"explicit split_date {cutoff.isoformat()} yields an empty train or test split"
            )
        return train, test

    total = len(matches)
    best_cutoff = unique_dates[-1]
    best_gap = float("inf")
    suffix_count = 0
    for idx in range(len(unique_dates) - 1, 0, -1):
        suffix_count += counts_by_date[unique_dates[idx]]
        frac = suffix_count / total
        gap = abs(frac - test_fraction)
        if gap < best_gap:
            best_gap = gap
            best_cutoff = unique_dates[idx]

    train = [m for m in matches if m.tournament_date < best_cutoff]
    test = [m for m in matches if m.tournament_date >= best_cutoff]
    return train, test


def _build_archetype_lookup(
    train_matches: Sequence[MatchupRecord],
) -> dict[tuple[str, str], tuple[int, int]]:
    wins_by_pair: dict[tuple[str, str], int] = defaultdict(int)
    matches_by_pair: dict[tuple[str, str], int] = defaultdict(int)
    for match in train_matches:
        a, b = match.archetype_a_id, match.archetype_b_id
        if not a or not b or a == "unclassified" or b == "unclassified" or a == b:
            continue
        matches_by_pair[(a, b)] += 1
        matches_by_pair[(b, a)] += 1
        if match.a_won:
            wins_by_pair[(a, b)] += 1
        else:
            wins_by_pair[(b, a)] += 1
    return {pair: (wins_by_pair[pair], count) for pair, count in matches_by_pair.items()}


def _fit_linear_baseline(
    train_matches: Sequence[MatchupRecord],
    deck_feats: Mapping[str, Mapping[str, float]],
    single_feature_names: Sequence[str],
) -> Pipeline:
    x_rows: list[np.ndarray] = []
    y_rows: list[int] = []
    for match in train_matches:
        va = np.asarray([deck_feats[match.entry_a_id][n] for n in single_feature_names], float)
        vb = np.asarray([deck_feats[match.entry_b_id][n] for n in single_feature_names], float)
        diff = va - vb
        label = 1 if match.a_won else 0
        x_rows.append(diff)
        y_rows.append(label)
        x_rows.append(-diff)
        y_rows.append(1 - label)
    pipe = make_pipeline(StandardScaler(), LogisticRegression(max_iter=1000))
    pipe.fit(np.asarray(x_rows, dtype=np.float64), np.asarray(y_rows, dtype=np.int32))
    return pipe


def _score_method(method: str, y_true: np.ndarray, probs: np.ndarray) -> BenchmarkMethodMetrics:
    clipped = np.clip(probs, 1e-6, 1.0 - 1e-6)
    auc_val: float | None = (
        float(roc_auc_score(y_true, probs)) if len(np.unique(y_true)) > 1 else None
    )
    return BenchmarkMethodMetrics(
        method=method,
        auc=auc_val,
        log_loss=float(log_loss(y_true, clipped, labels=[0, 1])),
        brier_score=float(brier_score_loss(y_true, clipped)),
        accuracy=float(accuracy_score(y_true, (probs >= 0.5).astype(int))),
    )


def evaluate_time_split_benchmark(
    matches: Sequence[MatchupRecord],
    entry_decks: Mapping[str, Mapping[str, float]],
    catalog: Mapping[str, CatalogCardMeta],
    *,
    test_fraction: float = 0.2,
    split_date: date | str | None = None,
    prior_strength: float = DEFAULT_MATCHUP_PRIOR_STRENGTH,
    max_pokemon_cards: int = 24,
    max_trainer_cards: int = 16,
    min_card_entries: int = 1,
    random_state: int = 42,
    lgbm_params: Mapping[str, Any] | None = None,
) -> tuple[SymmetricLightGBMModel, TimeSplitBenchmarkReport]:
    """Benchmark raw lookup, Empirical Bayes, linear baseline, and LightGBM on a Time Split."""
    valid_matches = _filter_valid_matches(matches, entry_decks)
    train_matches, test_matches = time_based_split(
        valid_matches,
        test_fraction=test_fraction,
        split_date=split_date,
    )

    model = train_symmetric_lightgbm(
        train_matches,
        entry_decks,
        catalog,
        max_pokemon_cards=max_pokemon_cards,
        max_trainer_cards=max_trainer_cards,
        min_card_entries=min_card_entries,
        random_state=random_state,
        lgbm_params=lgbm_params,
    )
    selected_cards = model.selected_card_ids
    single_names = deck_feature_names(selected_cards)

    all_used_entries = {m.entry_a_id for m in valid_matches} | {
        m.entry_b_id for m in valid_matches
    }
    deck_feats = {
        eid: extract_deck_features(entry_decks[eid], catalog, selected_cards)
        for eid in all_used_entries
    }

    lookup = _build_archetype_lookup(train_matches)
    linear_pipe = _fit_linear_baseline(train_matches, deck_feats, single_names)

    y_true = np.asarray([1 if m.a_won else 0 for m in test_matches], dtype=np.int32)
    raw_probs: list[float] = []
    eb_probs: list[float] = []
    linear_diffs: list[np.ndarray] = []
    feature_pairs: list[tuple[Mapping[str, float], Mapping[str, float]]] = []
    unseen_count = 0

    for match in test_matches:
        a_arch, b_arch = match.archetype_a_id, match.archetype_b_id
        cell = lookup.get((a_arch, b_arch))
        if cell is None:
            raw_probs.append(0.5)
            eb_probs.append(0.5)
            if a_arch != b_arch:
                unseen_count += 1
        else:
            wins, total_matches = cell
            raw_probs.append(wins / total_matches)
            eb_probs.append(
                empirical_bayes_win_rate(wins, total_matches, prior_strength=prior_strength)
            )

        fa = deck_feats[match.entry_a_id]
        fb = deck_feats[match.entry_b_id]
        va = np.asarray([fa[n] for n in single_names], dtype=np.float64)
        vb = np.asarray([fb[n] for n in single_names], dtype=np.float64)
        linear_diffs.append(va - vb)
        feature_pairs.append((fa, fb))

    linear_probs = np.asarray(
        linear_pipe.predict_proba(np.asarray(linear_diffs, dtype=np.float64))[:, 1],
        dtype=np.float64,
    )
    lgbm_probs = model.predict_pair_probs_from_features(feature_pairs)

    train_dates = [m.tournament_date for m in train_matches]
    test_dates = [m.tournament_date for m in test_matches]
    report = TimeSplitBenchmarkReport(
        train_start_date=min(train_dates).isoformat(),
        train_end_date=max(train_dates).isoformat(),
        test_start_date=min(test_dates).isoformat(),
        test_end_date=max(test_dates).isoformat(),
        n_train_matches=len(train_matches),
        n_test_matches=len(test_matches),
        n_train_tournaments=len({m.tournament_id for m in train_matches}),
        n_test_tournaments=len({m.tournament_id for m in test_matches}),
        unseen_archetype_pair_fraction=unseen_count / len(test_matches),
        prior_strength=float(prior_strength),
        raw_lookup=_score_method("raw_lookup", y_true, np.asarray(raw_probs, dtype=np.float64)),
        empirical_bayes=_score_method(
            "empirical_bayes", y_true, np.asarray(eb_probs, dtype=np.float64)
        ),
        linear_baseline=_score_method("linear_baseline", y_true, linear_probs),
        lightgbm=_score_method("lightgbm", y_true, lgbm_probs),
    )
    return model.with_benchmark(report), report


def load_gold_training_data(
    duckdb_path: Path | str,
    *,
    format_era_id: str | None = None,
) -> tuple[dict[str, CatalogCardMeta], dict[str, dict[str, float]], list[MatchupRecord]]:
    """Load Card catalog, Submitted Decklists, and decisive Eligible Matches from Gold DuckDB."""
    resolved = Path(duckdb_path)
    with duckdb.connect(str(resolved), read_only=True) as con:
        catalog = load_catalog_card_meta_duckdb(con)

        era_clause = ""
        era_params: list[Any] = []
        if format_era_id:
            era_clause = " AND e.format_era_id = ?"
            era_params.append(format_era_id)

        deck_rows = con.execute(
            f"""
            SELECT
                ec.entry_id,
                ec.card_id,
                CAST(ec.card_count AS DOUBLE) AS card_count
            FROM fct_entry_cards AS ec
            INNER JOIN fct_entries AS e
                ON ec.entry_id = e.entry_id
            WHERE e.is_eligible
              AND e.has_decklist
              AND NOT e.is_multi_deck
              AND e.decklist_card_count = 20
              AND ec.card_id IS NOT NULL
              AND ec.card_count >= 1
              {era_clause}
            ORDER BY ec.entry_id ASC, ec.card_id ASC
            """,
            era_params,
        ).fetchall()

        raw_entry_decks: dict[str, dict[str, float]] = defaultdict(dict)
        for row in deck_rows:
            raw_entry_decks[str(row[0])][str(row[1])] = float(row[2])
        # Keep only complete 20-card Submitted Decklists fully aligned to catalog Cards.
        entry_decks = {
            eid: counts
            for eid, counts in raw_entry_decks.items()
            if round(sum(counts.values())) == 20
        }

        match_era_clause = " AND format_era_id = ?" if format_era_id else ""
        match_rows = con.execute(
            f"""
            SELECT
                match_id,
                tournament_id,
                tournament_date,
                entry_id,
                opponent_entry_id,
                COALESCE(archetype_id, 'unclassified') AS archetype_id,
                COALESCE(opponent_archetype_id, 'unclassified') AS opponent_archetype_id,
                is_win
            FROM fct_matches
            WHERE is_eligible
              AND perspective = 'p1'
              AND result_status = 'win'
              {match_era_clause}
            ORDER BY tournament_date ASC, tournament_id ASC, match_id ASC
            """,
            era_params,
        ).fetchall()

    matches: list[MatchupRecord] = []
    for row in match_rows:
        entry_a = str(row[3])
        entry_b = str(row[4])
        if entry_a not in entry_decks or entry_b not in entry_decks:
            continue
        raw_date = row[2]
        tdate = (
            raw_date
            if isinstance(raw_date, date) and not isinstance(raw_date, datetime)
            else raw_date.date()
            if isinstance(raw_date, datetime)
            else date.fromisoformat(str(raw_date))
        )
        matches.append(
            MatchupRecord(
                match_id=str(row[0]),
                tournament_id=str(row[1]),
                tournament_date=tdate,
                entry_a_id=entry_a,
                entry_b_id=entry_b,
                archetype_a_id=str(row[5]),
                archetype_b_id=str(row[6]),
                a_won=bool(row[7]),
            )
        )
    return catalog, dict(entry_decks), matches


def train_and_save_from_duckdb(
    duckdb_path: Path | str = GOLD_DUCKDB,
    output_path: Path | str = GOLD_MODEL_PATH,
    *,
    format_era_id: str | None = None,
    test_fraction: float = 0.2,
    split_date: date | str | None = None,
    prior_strength: float = DEFAULT_MATCHUP_PRIOR_STRENGTH,
    max_pokemon_cards: int = 24,
    max_trainer_cards: int = 16,
    min_card_entries: int = 1,
    random_state: int = 42,
    lgbm_params: Mapping[str, Any] | None = None,
) -> tuple[SymmetricLightGBMModel, TimeSplitBenchmarkReport]:
    """Run Time-based Split benchmark on Gold DuckDB, then train & persist full versioned model."""
    catalog, entry_decks, matches = load_gold_training_data(
        duckdb_path,
        format_era_id=format_era_id,
    )
    _eval_model, report = evaluate_time_split_benchmark(
        matches,
        entry_decks,
        catalog,
        test_fraction=test_fraction,
        split_date=split_date,
        prior_strength=prior_strength,
        max_pokemon_cards=max_pokemon_cards,
        max_trainer_cards=max_trainer_cards,
        min_card_entries=min_card_entries,
        random_state=random_state,
        lgbm_params=lgbm_params,
    )
    final_model = train_symmetric_lightgbm(
        matches,
        entry_decks,
        catalog,
        max_pokemon_cards=max_pokemon_cards,
        max_trainer_cards=max_trainer_cards,
        min_card_entries=min_card_entries,
        random_state=random_state,
        lgbm_params=lgbm_params,
        benchmark=report,
    )
    final_model.save(output_path)
    return final_model, report


def _format_benchmark_report(report: TimeSplitBenchmarkReport) -> str:
    lines = [
        f"Time-based Split: train {report.train_start_date}..{report.train_end_date} "
        f"({report.n_train_matches} matches / {report.n_train_tournaments} tournaments) -> "
        f"test {report.test_start_date}..{report.test_end_date} "
        f"({report.n_test_matches} matches / {report.n_test_tournaments} tournaments)",
        f"Unseen archetype pair fraction: {report.unseen_archetype_pair_fraction * 100:.1f}% "
        f"(EB prior_strength={report.prior_strength:.1f})",
    ]
    for label, metrics in (
        ("Raw Lookup       ", report.raw_lookup),
        ("Empirical Bayes  ", report.empirical_bayes),
        ("Linear Baseline  ", report.linear_baseline),
        ("Symmetric LGBM   ", report.lightgbm),
    ):
        auc_txt = f"{metrics.auc:.4f}" if metrics.auc is not None else "N/A   "
        lines.append(
            f"  {label} | AUC={auc_txt} | LogLoss={metrics.log_loss:.4f} "
            f"| Brier={metrics.brier_score:.4f} | Acc={metrics.accuracy * 100:.1f}%"
        )
    return "\n".join(lines)


def main() -> None:
    """CLI: python -m analysis.matchup_model — Time-based Split benchmark & save Gold model."""
    model, report = train_and_save_from_duckdb(GOLD_DUCKDB, GOLD_MODEL_PATH)
    print(_format_benchmark_report(report))
    print(
        f"Saved v{model.metadata.artifact_version} symmetric LightGBM artifact -> {GOLD_MODEL_PATH}"
    )


if __name__ == "__main__":
    main()
