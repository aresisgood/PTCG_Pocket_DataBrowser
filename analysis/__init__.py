"""PTCG Pocket meta analytics, calibrated statistics, and matchup modeling package.

Runtime queries are unified behind ``AnalysisEngine`` backed by verified Gold DuckDB
and optional symmetric LightGBM artifacts. Offline model training APIs are exposed
lazily so importing ``analysis`` never eagerly pulls ML dependencies.
"""

from typing import TYPE_CHECKING, Any

from .archetype_deep_dive import (
    ArchetypeDeepDiveOptions,
    ArchetypeDetail,
    ArchetypeDetailQuery,
    ArchetypeOption,
    CardLiftRecord,
    CardRole,
    ConsensusCard,
)
from .card_catalog import (
    CardAttack,
    CardDetail,
    CardFilterOptions,
    CardPrintRecord,
    CardRecord,
    CardSearchPage,
    CardSearchQuery,
    SetOption,
)
from .deck_codec import (
    DeckCardInput,
    ParsedDecklist,
    decode_deck_share_param,
    encode_deck_share_param,
    format_decklist_text,
    parse_decklist_text,
)
from .deck_diagnosis import (
    MAX_COPIES_PER_CARD_NAME,
    MIN_BASIC_POKEMON,
    REQUIRED_DECK_SIZE,
    ArchetypeMatchCandidate,
    CalibratedMatchupSummary,
    DeckDiagnosisOptions,
    DeckDiagnosisQuery,
    DeckDiagnosisResult,
    DeckDiagnosisThresholds,
    DeckRuleViolation,
    DeckValidationResult,
    DeckViolationCode,
    NormalizedDeckCard,
)
from .matchup_matrix import (
    DEFAULT_MATCHUP_PRIOR_STRENGTH,
    MatchupMatrix,
    MatchupMatrixArchetype,
    MatchupMatrixCell,
    MatchupMatrixQuery,
    empirical_bayes_win_rate,
    wilson_ci_95,
)
from .meta_overview import (
    FormatEraOption,
    MatchPhaseFilter,
    MetaArchetypeStats,
    MetaFilterOptions,
    MetaOverview,
    MetaQuery,
    MetaTrendPoint,
    MetaTrends,
    TournamentTierFilter,
)
from .model_types import (
    BenchmarkMethodMetrics,
    MatchupModelMetadata,
    MlMetaPrediction,
    ModelArtifactError,
    ModelTrainingPeriod,
    ShapAttribution,
    TimeSplitBenchmarkReport,
)
from .release_manifest import (
    DEFAULT_DUCKDB_FILENAME,
    DEFAULT_MODEL_FILENAME,
    MANIFEST_FILENAME,
    RELEASE_MANIFEST_VERSION,
    ArtifactFileInfo,
    ReleaseArtifactError,
    ReleaseDatasetSummary,
    ReleaseManifest,
    ReleaseModelSummary,
    compute_file_sha256,
    describe_artifact_file,
    format_timestamp_tw,
    load_release_manifest,
    verify_artifact_file,
    verify_release_bundle,
    write_release_manifest,
)
from .runtime import (
    AnalysisArtifactError,
    AnalysisEngine,
    PredictionPolicy,
)

if TYPE_CHECKING:
    from .matchup_model import (
        SymmetricLightGBMModel,
        evaluate_time_split_benchmark,
        time_based_split,
        train_and_save_from_duckdb,
    )

__all__ = [
    "AnalysisArtifactError",
    "AnalysisEngine",
    "ArchetypeDeepDiveOptions",
    "ArchetypeDetail",
    "ArchetypeDetailQuery",
    "ArchetypeMatchCandidate",
    "ArchetypeOption",
    "ArtifactFileInfo",
    "BenchmarkMethodMetrics",
    "CalibratedMatchupSummary",
    "CardAttack",
    "CardDetail",
    "CardFilterOptions",
    "CardLiftRecord",
    "CardPrintRecord",
    "CardRecord",
    "CardRole",
    "CardSearchPage",
    "CardSearchQuery",
    "ConsensusCard",
    "DEFAULT_DUCKDB_FILENAME",
    "DEFAULT_MATCHUP_PRIOR_STRENGTH",
    "DEFAULT_MODEL_FILENAME",
    "DeckCardInput",
    "DeckDiagnosisOptions",
    "DeckDiagnosisQuery",
    "DeckDiagnosisResult",
    "DeckDiagnosisThresholds",
    "DeckRuleViolation",
    "DeckValidationResult",
    "DeckViolationCode",
    "FormatEraOption",
    "MANIFEST_FILENAME",
    "MAX_COPIES_PER_CARD_NAME",
    "MIN_BASIC_POKEMON",
    "MatchPhaseFilter",
    "MatchupMatrix",
    "MatchupMatrixArchetype",
    "MatchupMatrixCell",
    "MatchupMatrixQuery",
    "MatchupModelMetadata",
    "MetaArchetypeStats",
    "MetaFilterOptions",
    "MetaOverview",
    "MetaQuery",
    "MetaTrendPoint",
    "MetaTrends",
    "MlMetaPrediction",
    "ModelArtifactError",
    "ModelTrainingPeriod",
    "NormalizedDeckCard",
    "ParsedDecklist",
    "PredictionPolicy",
    "RELEASE_MANIFEST_VERSION",
    "REQUIRED_DECK_SIZE",
    "ReleaseArtifactError",
    "ReleaseDatasetSummary",
    "ReleaseManifest",
    "ReleaseModelSummary",
    "SetOption",
    "ShapAttribution",
    "SymmetricLightGBMModel",
    "TimeSplitBenchmarkReport",
    "TournamentTierFilter",
    "compute_file_sha256",
    "decode_deck_share_param",
    "describe_artifact_file",
    "empirical_bayes_win_rate",
    "encode_deck_share_param",
    "evaluate_time_split_benchmark",
    "format_decklist_text",
    "format_timestamp_tw",
    "load_release_manifest",
    "parse_decklist_text",
    "time_based_split",
    "train_and_save_from_duckdb",
    "verify_artifact_file",
    "verify_release_bundle",
    "wilson_ci_95",
    "write_release_manifest",
]


def __getattr__(name: str) -> Any:
    """Lazily expose offline ML trainer/evaluator APIs without loading ML libraries."""
    if name in {
        "SymmetricLightGBMModel",
        "evaluate_time_split_benchmark",
        "time_based_split",
        "train_and_save_from_duckdb",
    }:
        from . import matchup_model

        return getattr(matchup_model, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
