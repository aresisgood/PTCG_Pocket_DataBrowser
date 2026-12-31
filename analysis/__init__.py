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
    from .model import ModelArtifactError, train_model

__all__ = [
    "AnalysisArtifactError",
    "AnalysisEngine",
    "AnalysisSnapshot",
    "ArchetypeDeepDiveOptions",
    "ArchetypeDetail",
    "ArchetypeDetailQuery",
    "ArchetypeIdentity",
    "ArchetypeOption",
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
    "DEFAULT_MATCHUP_PRIOR_STRENGTH",
    "FormatEraOption",
    "MatchPhaseFilter",
    "MatchupMatrix",
    "MatchupMatrixArchetype",
    "MatchupMatrixCell",
    "MatchupMatrixQuery",
    "MatchupSummary",
    "MetaArchetype",
    "MetaArchetypeStats",
    "MetaFilterOptions",
    "MetaOverview",
    "MetaQuery",
    "MetaSnapshot",
    "MetaTrendPoint",
    "MetaTrends",
    "ModelArtifactError",
    "Prediction",
    "PredictionPolicy",
    "SetOption",
    "TournamentTierFilter",
    "build_analysis",
    "empirical_bayes_win_rate",
    "train_model",
    "wilson_ci_95",
]


def __getattr__(name: str) -> Any:
    """Lazily expose offline builder/trainer APIs without loading sklearn."""
    if name == "build_analysis":
        from .build import build_analysis
        return build_analysis
    if name in {"ModelArtifactError", "train_model"}:
        from .model import ModelArtifactError, train_model
        return {"ModelArtifactError": ModelArtifactError,
                "train_model": train_model}[name]
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
