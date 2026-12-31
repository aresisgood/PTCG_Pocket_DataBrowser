"""勝率分析套件。

模組:
    matchups - 由對戰紀錄計算原型對戰矩陣、整體勝率、Meta 佔比
    classify - 牌組 → 最近的已知原型（卡片重疊度）
    predict  - 綜合對戰表 + Meta 佔比 → 預估勝率 + 信心度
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
    load_release_manifest,
    verify_artifact_file,
    verify_release_bundle,
    write_release_manifest,
)
from .runtime import (
    AnalysisArtifactError,
    AnalysisEngine,
    AnalysisSnapshot,
    ArchetypeIdentity,
    MatchupSummary,
    MetaArchetype,
    MetaSnapshot,
    Prediction,
    PredictionPolicy,
)

if TYPE_CHECKING:
    from .build import build_analysis
    from .matchup_model import (
        SymmetricLightGBMModel,
        evaluate_time_split_benchmark,
        time_based_split,
        train_and_save_from_duckdb,
    )
    from .model import train_model

__all__ = [
    "AnalysisArtifactError",
    "AnalysisEngine",
    "AnalysisSnapshot",
    "ArchetypeDeepDiveOptions",
    "ArchetypeDetail",
    "ArchetypeDetailQuery",
    "ArchetypeIdentity",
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
    "MatchupSummary",
    "MetaArchetype",
    "MetaArchetypeStats",
    "MetaFilterOptions",
    "MetaOverview",
    "MetaQuery",
    "MetaSnapshot",
    "MetaTrendPoint",
    "MetaTrends",
    "MlMetaPrediction",
    "ModelArtifactError",
    "ModelTrainingPeriod",
    "NormalizedDeckCard",
    "ParsedDecklist",
    "Prediction",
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
    "build_analysis",
    "compute_file_sha256",
    "decode_deck_share_param",
    "describe_artifact_file",
    "empirical_bayes_win_rate",
    "encode_deck_share_param",
    "evaluate_time_split_benchmark",
    "format_decklist_text",
    "load_release_manifest",
    "parse_decklist_text",
    "time_based_split",
    "train_and_save_from_duckdb",
    "train_model",
    "verify_artifact_file",
    "verify_release_bundle",
    "wilson_ci_95",
    "write_release_manifest",
]


def __getattr__(name: str) -> Any:
    """Lazily expose offline builder/trainer APIs without loading ML libraries."""
    if name == "build_analysis":
        from .build import build_analysis
        return build_analysis
    if name == "train_model":
        from .model import train_model
        return train_model
    if name in {
        "SymmetricLightGBMModel",
        "evaluate_time_split_benchmark",
        "time_based_split",
        "train_and_save_from_duckdb",
    }:
        from . import matchup_model

        return getattr(matchup_model, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
