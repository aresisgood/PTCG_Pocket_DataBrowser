"""Lightweight domain types and errors for ML matchup models (no eager ML imports)."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import date, datetime
from typing import Any, Literal

ShapDirection = Literal["positive", "negative"]


class ModelArtifactError(RuntimeError):
    """A present ML artifact is corrupt or incompatible."""


@dataclass(frozen=True, slots=True)
class ModelTrainingPeriod:
    """Inclusive date span and volume of Eligible Tournaments used to fit a model."""

    start_date: str
    end_date: str
    tournaments: int
    matches: int

    def __post_init__(self) -> None:
        try:
            start = date.fromisoformat(self.start_date)
            end = date.fromisoformat(self.end_date)
        except (TypeError, ValueError) as exc:
            raise ValueError("training_period dates must be ISO YYYY-MM-DD strings") from exc
        if start > end:
            raise ValueError("training_period start_date cannot be after end_date")
        if type(self.tournaments) is not int or self.tournaments < 1:
            raise ValueError("training_period tournaments must be a positive integer")
        if type(self.matches) is not int or self.matches < 1:
            raise ValueError("training_period matches must be a positive integer")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ModelTrainingPeriod:
        if not isinstance(data, dict):
            raise ValueError("training_period must be a dict")
        return cls(
            start_date=data["start_date"],
            end_date=data["end_date"],
            tournaments=data["tournaments"],
            matches=data["matches"],
        )


@dataclass(frozen=True, slots=True)
class BenchmarkMethodMetrics:
    """Classification and calibration metrics for one benchmark method."""

    method: str
    auc: float | None
    log_loss: float
    brier_score: float
    accuracy: float

    def __post_init__(self) -> None:
        if not isinstance(self.method, str) or not self.method:
            raise ValueError("method must be a non-empty string")
        if self.auc is not None and (
            not isinstance(self.auc, (int, float))
            or isinstance(self.auc, bool)
            or not 0.0 <= float(self.auc) <= 1.0
        ):
            raise ValueError("auc must be between 0 and 1 or None")
        for field_name, value in (
            ("log_loss", self.log_loss),
            ("brier_score", self.brier_score),
            ("accuracy", self.accuracy),
        ):
            if not isinstance(value, (int, float)) or isinstance(value, bool) or value < 0.0:
                raise ValueError(f"{field_name} must be a non-negative float")
        if self.accuracy > 1.0 or self.brier_score > 1.0:
            raise ValueError("accuracy and brier_score must be <= 1.0")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> BenchmarkMethodMetrics:
        if not isinstance(data, dict):
            raise ValueError("benchmark method metrics must be a dict")
        auc_raw = data.get("auc")
        return cls(
            method=str(data["method"]),
            auc=float(auc_raw) if auc_raw is not None else None,
            log_loss=float(data["log_loss"]),
            brier_score=float(data["brier_score"]),
            accuracy=float(data["accuracy"]),
        )


@dataclass(frozen=True, slots=True)
class TimeSplitBenchmarkReport:
    """Four-method offline evaluation report computed on a strict Time-based Split."""

    train_start_date: str
    train_end_date: str
    test_start_date: str
    test_end_date: str
    n_train_matches: int
    n_test_matches: int
    n_train_tournaments: int
    n_test_tournaments: int
    unseen_archetype_pair_fraction: float
    prior_strength: float
    raw_lookup: BenchmarkMethodMetrics
    empirical_bayes: BenchmarkMethodMetrics
    linear_baseline: BenchmarkMethodMetrics
    lightgbm: BenchmarkMethodMetrics

    def __post_init__(self) -> None:
        try:
            train_start = date.fromisoformat(self.train_start_date)
            train_end = date.fromisoformat(self.train_end_date)
            test_start = date.fromisoformat(self.test_start_date)
            test_end = date.fromisoformat(self.test_end_date)
        except (TypeError, ValueError) as exc:
            raise ValueError("benchmark report dates must be ISO YYYY-MM-DD strings") from exc
        if train_start > train_end or test_start > test_end:
            raise ValueError("benchmark date range is inverted")
        if train_end >= test_start:
            raise ValueError("Time-based Split requires train_end_date < test_start_date")

    def to_dict(self) -> dict[str, Any]:
        return {
            "train_start_date": self.train_start_date,
            "train_end_date": self.train_end_date,
            "test_start_date": self.test_start_date,
            "test_end_date": self.test_end_date,
            "n_train_matches": self.n_train_matches,
            "n_test_matches": self.n_test_matches,
            "n_train_tournaments": self.n_train_tournaments,
            "n_test_tournaments": self.n_test_tournaments,
            "unseen_archetype_pair_fraction": self.unseen_archetype_pair_fraction,
            "prior_strength": self.prior_strength,
            "raw_lookup": self.raw_lookup.to_dict(),
            "empirical_bayes": self.empirical_bayes.to_dict(),
            "linear_baseline": self.linear_baseline.to_dict(),
            "lightgbm": self.lightgbm.to_dict(),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> TimeSplitBenchmarkReport:
        if not isinstance(data, dict):
            raise ValueError("evaluation_metrics must be a dict")
        return cls(
            train_start_date=str(data["train_start_date"]),
            train_end_date=str(data["train_end_date"]),
            test_start_date=str(data["test_start_date"]),
            test_end_date=str(data["test_end_date"]),
            n_train_matches=int(data["n_train_matches"]),
            n_test_matches=int(data["n_test_matches"]),
            n_train_tournaments=int(data["n_train_tournaments"]),
            n_test_tournaments=int(data["n_test_tournaments"]),
            unseen_archetype_pair_fraction=float(data["unseen_archetype_pair_fraction"]),
            prior_strength=float(data["prior_strength"]),
            raw_lookup=BenchmarkMethodMetrics.from_dict(data["raw_lookup"]),
            empirical_bayes=BenchmarkMethodMetrics.from_dict(data["empirical_bayes"]),
            linear_baseline=BenchmarkMethodMetrics.from_dict(data["linear_baseline"]),
            lightgbm=BenchmarkMethodMetrics.from_dict(data["lightgbm"]),
        )


@dataclass(frozen=True, slots=True)
class ShapAttribution:
    """Single interpretable SHAP contribution pushing predicted win rate up or down."""

    feature_key: str
    label: str
    shap_value: float
    direction: ShapDirection
    feature_value: float | None = None


@dataclass(frozen=True, slots=True)
class MatchupModelMetadata:
    """Versioned metadata stored alongside a trained symmetric LightGBM artifact."""

    artifact_version: int
    model_type: str
    trained_at: str
    training_period: ModelTrainingPeriod
    feature_count: int
    selected_card_count: int
    benchmark: TimeSplitBenchmarkReport | None = None

    def __post_init__(self) -> None:
        try:
            datetime.fromisoformat(self.trained_at)
        except (TypeError, ValueError) as exc:
            raise ValueError("trained_at must be ISO-8601") from exc


@dataclass(frozen=True, slots=True)
class MlMetaPrediction:
    """Runtime symmetric LightGBM meta win-rate estimate and aggregated SHAP attributions."""

    win_rate: float
    shap_attributions: tuple[ShapAttribution, ...]
    opponents_evaluated: int
    meta_coverage: float
    model_metadata: MatchupModelMetadata
