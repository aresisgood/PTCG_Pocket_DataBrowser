"""Versioned Release Manifest contract and SHA-256 bundle verification (ADR-0006)."""

from __future__ import annotations

import hashlib
import json
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from .model_types import (
    BenchmarkMethodMetrics,
    MatchupModelMetadata,
    ModelTrainingPeriod,
    TimeSplitBenchmarkReport,
)

RELEASE_MANIFEST_VERSION = 1
MANIFEST_FILENAME = "manifest.json"
DEFAULT_DUCKDB_FILENAME = "analytics.duckdb"
DEFAULT_MODEL_FILENAME = "model.joblib"
TEMPORARY_SUFFIX = ".tmp"

_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
_SAFE_FILENAME_RE = re.compile(r"^[A-Za-z0-9._-]+$")


class ReleaseArtifactError(RuntimeError):
    """Raised when a Release manifest or any referenced artifact fails verification."""


def _validate_iso_date(value: Any, *, field_name: str) -> str:
    if not isinstance(value, str) or not value:
        raise ReleaseArtifactError(f"{field_name} must be an ISO YYYY-MM-DD string")
    try:
        date.fromisoformat(value)
    except ValueError as exc:
        raise ReleaseArtifactError(f"{field_name} must be an ISO YYYY-MM-DD string") from exc
    return value


def _validate_non_negative_int(value: Any, *, field_name: str) -> int:
    if type(value) is not int or value < 0:
        raise ReleaseArtifactError(f"{field_name} must be a non-negative integer")
    return value


def _validate_positive_int(value: Any, *, field_name: str) -> int:
    if type(value) is not int or value < 1:
        raise ReleaseArtifactError(f"{field_name} must be a positive integer")
    return value


def format_timestamp_tw(iso_timestamp: str) -> str:
    """Format an ISO-8601 timestamp into Taiwan YYYY/MM/DD HH:MM UTC display text."""
    dt = datetime.fromisoformat(iso_timestamp)
    if dt.tzinfo is not None:
        dt = dt.astimezone(UTC)
        return dt.strftime("%Y/%m/%d %H:%M UTC")
    return dt.strftime("%Y/%m/%d %H:%M")


def validate_safe_token(value: Any, *, field_name: str = "filename") -> str:
    """Ensure a filename or version token is single-segment with no path traversal."""
    if (
        not isinstance(value, str)
        or not value
        or value in {".", ".."}
        or "/" in value
        or "\\" in value
        or not _SAFE_FILENAME_RE.match(value)
    ):
        raise ReleaseArtifactError(f"invalid {field_name} {value!r}")
    return value


@dataclass(frozen=True, slots=True)
class ArtifactFileInfo:
    """Integrity descriptor for a single file inside a verified Release bundle."""

    filename: str
    sha256: str
    size_bytes: int

    def __post_init__(self) -> None:
        validate_safe_token(self.filename, field_name="artifact filename")
        if not isinstance(self.sha256, str) or not _HEX64_RE.match(self.sha256):
            raise ReleaseArtifactError(
                f"invalid sha256 digest for {self.filename!r}: must be 64 lowercase hex chars"
            )
        _validate_positive_int(self.size_bytes, field_name=f"{self.filename}.size_bytes")

    def to_dict(self) -> dict[str, Any]:
        return {
            "filename": self.filename,
            "sha256": self.sha256,
            "size_bytes": self.size_bytes,
        }

    @classmethod
    def from_dict(cls, data: Any) -> ArtifactFileInfo:
        if not isinstance(data, Mapping):
            raise ReleaseArtifactError("artifact descriptor must be a mapping")
        try:
            return cls(
                filename=data["filename"],
                sha256=data["sha256"],
                size_bytes=data["size_bytes"],
            )
        except KeyError as exc:
            raise ReleaseArtifactError(f"missing artifact field {exc}") from exc


@dataclass(frozen=True, slots=True)
class ReleaseDatasetSummary:
    """Authoritative coverage date span and row volume extracted from Gold DuckDB."""

    date_start: str | None
    date_end: str | None
    eligible_tournaments: int
    total_entries: int
    total_matches: int
    cards: int
    card_prints: int
    format_eras: tuple[str, ...]
    latest_format_era_id: str | None

    def __post_init__(self) -> None:
        if (self.date_start is None) != (self.date_end is None):
            raise ReleaseArtifactError("dataset date_start and date_end must both be set or None")
        if self.date_start is not None and self.date_end is not None:
            start = date.fromisoformat(_validate_iso_date(self.date_start, field_name="date_start"))
            end = date.fromisoformat(_validate_iso_date(self.date_end, field_name="date_end"))
            if start > end:
                raise ReleaseArtifactError("dataset date_start cannot be after date_end")
        _validate_non_negative_int(self.eligible_tournaments, field_name="eligible_tournaments")
        _validate_non_negative_int(self.total_entries, field_name="total_entries")
        _validate_non_negative_int(self.total_matches, field_name="total_matches")
        _validate_non_negative_int(self.cards, field_name="cards")
        _validate_non_negative_int(self.card_prints, field_name="card_prints")
        if any(not isinstance(era, str) or not era for era in self.format_eras):
            raise ReleaseArtifactError("format_eras must contain non-empty strings")
        if self.latest_format_era_id is not None and (
            not isinstance(self.latest_format_era_id, str) or not self.latest_format_era_id
        ):
            raise ReleaseArtifactError("latest_format_era_id must be a non-empty string or None")

    def to_dict(self) -> dict[str, Any]:
        return {
            "date_start": self.date_start,
            "date_end": self.date_end,
            "eligible_tournaments": self.eligible_tournaments,
            "total_entries": self.total_entries,
            "total_matches": self.total_matches,
            "cards": self.cards,
            "card_prints": self.card_prints,
            "format_eras": list(self.format_eras),
            "latest_format_era_id": self.latest_format_era_id,
        }

    @classmethod
    def from_dict(cls, data: Any) -> ReleaseDatasetSummary:
        if not isinstance(data, Mapping):
            raise ReleaseArtifactError("dataset summary must be a mapping")
        try:
            raw_eras = data["format_eras"]
            if not isinstance(raw_eras, list):
                raise ReleaseArtifactError("dataset.format_eras must be a list")
            return cls(
                date_start=data["date_start"],
                date_end=data["date_end"],
                eligible_tournaments=data["eligible_tournaments"],
                total_entries=data["total_entries"],
                total_matches=data["total_matches"],
                cards=data["cards"],
                card_prints=data["card_prints"],
                format_eras=tuple(raw_eras),
                latest_format_era_id=data["latest_format_era_id"],
            )
        except KeyError as exc:
            raise ReleaseArtifactError(f"missing dataset field {exc}") from exc


@dataclass(frozen=True, slots=True)
class ReleaseModelSummary:
    """Published ML artifact metadata and Time-based Split benchmark summary."""

    artifact_version: int
    model_type: str
    trained_at: str
    training_period: ModelTrainingPeriod
    feature_count: int
    selected_card_count: int
    benchmark: TimeSplitBenchmarkReport

    def __post_init__(self) -> None:
        _validate_positive_int(self.artifact_version, field_name="model.artifact_version")
        if not isinstance(self.model_type, str) or not self.model_type.strip():
            raise ReleaseArtifactError("model.model_type must be a non-empty string")
        try:
            datetime.fromisoformat(self.trained_at)
        except (TypeError, ValueError) as exc:
            raise ReleaseArtifactError("model.trained_at must be ISO-8601") from exc
        _validate_positive_int(self.feature_count, field_name="model.feature_count")
        _validate_non_negative_int(self.selected_card_count, field_name="model.selected_card_count")

    @classmethod
    def from_model_metadata(cls, metadata: MatchupModelMetadata) -> ReleaseModelSummary:
        if metadata.benchmark is None:
            raise ReleaseArtifactError("model metadata must include a TimeSplitBenchmarkReport")
        return cls(
            artifact_version=metadata.artifact_version,
            model_type=metadata.model_type,
            trained_at=metadata.trained_at,
            training_period=metadata.training_period,
            feature_count=metadata.feature_count,
            selected_card_count=metadata.selected_card_count,
            benchmark=metadata.benchmark,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "artifact_version": self.artifact_version,
            "model_type": self.model_type,
            "trained_at": self.trained_at,
            "training_period": self.training_period.to_dict(),
            "feature_count": self.feature_count,
            "selected_card_count": self.selected_card_count,
            "benchmark": self.benchmark.to_dict(),
        }

    @classmethod
    def from_dict(cls, data: Any) -> ReleaseModelSummary:
        if not isinstance(data, Mapping):
            raise ReleaseArtifactError("model summary must be a mapping")
        try:
            return cls(
                artifact_version=data["artifact_version"],
                model_type=data["model_type"],
                trained_at=data["trained_at"],
                training_period=ModelTrainingPeriod.from_dict(data["training_period"]),
                feature_count=data["feature_count"],
                selected_card_count=data["selected_card_count"],
                benchmark=TimeSplitBenchmarkReport.from_dict(data["benchmark"]),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise ReleaseArtifactError(f"invalid model summary: {exc}") from exc


@dataclass(frozen=True, slots=True)
class ReleaseManifest:
    """Top-level verified Release metadata written last by the Fail-Closed gate."""

    manifest_version: int
    release_version: str
    generated_at: str
    dataset: ReleaseDatasetSummary
    model: ReleaseModelSummary | None
    artifacts: Mapping[str, ArtifactFileInfo]

    def __post_init__(self) -> None:
        if type(self.manifest_version) is not int or (
            self.manifest_version != RELEASE_MANIFEST_VERSION
        ):
            raise ReleaseArtifactError(
                f"unsupported release manifest version {self.manifest_version!r}"
            )
        if not isinstance(self.release_version, str) or not self.release_version.strip():
            raise ReleaseArtifactError("release_version must be a non-empty string")
        try:
            datetime.fromisoformat(self.generated_at)
        except (TypeError, ValueError) as exc:
            raise ReleaseArtifactError("generated_at must be ISO-8601") from exc
        if not isinstance(self.artifacts, Mapping) or "duckdb" not in self.artifacts:
            raise ReleaseArtifactError("release manifest must declare a 'duckdb' artifact")
        has_model_artifact = "model" in self.artifacts
        if has_model_artifact != (self.model is not None):
            raise ReleaseArtifactError(
                "release manifest model summary must match presence of 'model' artifact"
            )
        object.__setattr__(self, "artifacts", dict(self.artifacts))

    @property
    def duckdb_artifact(self) -> ArtifactFileInfo:
        return self.artifacts["duckdb"]

    @property
    def model_artifact(self) -> ArtifactFileInfo | None:
        return self.artifacts.get("model")

    @property
    def lgbm_metrics(self) -> BenchmarkMethodMetrics | None:
        return self.model.benchmark.lightgbm if self.model is not None else None

    def to_dict(self) -> dict[str, Any]:
        return {
            "manifest_version": self.manifest_version,
            "release_version": self.release_version,
            "generated_at": self.generated_at,
            "dataset": self.dataset.to_dict(),
            "model": self.model.to_dict() if self.model is not None else None,
            "artifacts": {key: info.to_dict() for key, info in sorted(self.artifacts.items())},
        }

    @classmethod
    def from_dict(cls, data: Any) -> ReleaseManifest:
        if not isinstance(data, Mapping):
            raise ReleaseArtifactError("release manifest root must be a JSON object")
        version = data.get("manifest_version")
        if type(version) is not int or version != RELEASE_MANIFEST_VERSION:
            raise ReleaseArtifactError(f"unsupported release manifest version {version!r}")
        raw_artifacts = data.get("artifacts")
        if not isinstance(raw_artifacts, Mapping):
            raise ReleaseArtifactError("release manifest artifacts must be a mapping")
        try:
            artifacts = {
                str(key): ArtifactFileInfo.from_dict(value)
                for key, value in raw_artifacts.items()
            }
            raw_model = data.get("model")
            model = ReleaseModelSummary.from_dict(raw_model) if raw_model is not None else None
            return cls(
                manifest_version=version,
                release_version=data["release_version"],
                generated_at=data["generated_at"],
                dataset=ReleaseDatasetSummary.from_dict(data["dataset"]),
                model=model,
                artifacts=artifacts,
            )
        except KeyError as exc:
            raise ReleaseArtifactError(f"missing release manifest field {exc}") from exc


def compute_file_sha256(path: Path) -> str:
    """Stream a file in 1 MiB chunks and return its lowercase hex SHA-256 digest."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def describe_artifact_file(path: Path, *, filename: str | None = None) -> ArtifactFileInfo:
    """Inspect a local file and return its verified ArtifactFileInfo descriptor."""
    if not path.is_file():
        raise ReleaseArtifactError(f"artifact file is missing: {path}")
    size_bytes = path.stat().st_size
    if size_bytes <= 0:
        raise ReleaseArtifactError(f"artifact file is empty: {path}")
    return ArtifactFileInfo(
        filename=filename or path.name,
        sha256=compute_file_sha256(path),
        size_bytes=size_bytes,
    )


def verify_artifact_file(path: Path, expected: ArtifactFileInfo) -> None:
    """Verify a file exists and matches expected byte size and SHA-256 checksum."""
    if not path.is_file():
        raise ReleaseArtifactError(f"missing release artifact file: {path.name}")
    actual_size = path.stat().st_size
    if actual_size != expected.size_bytes:
        raise ReleaseArtifactError(
            f"size mismatch for {expected.filename}: expected {expected.size_bytes}, "
            f"got {actual_size}"
        )
    actual_sha = compute_file_sha256(path)
    if actual_sha != expected.sha256:
        raise ReleaseArtifactError(
            f"checksum mismatch for {expected.filename}: expected {expected.sha256}, "
            f"got {actual_sha}"
        )


def write_release_manifest(manifest: ReleaseManifest, path: Path) -> Path:
    """Atomically write manifest.json to disk."""
    path.parent.mkdir(parents=True, exist_ok=True)
    staging = path.with_name(f"{path.name}{TEMPORARY_SUFFIX}")
    payload = json.dumps(manifest.to_dict(), ensure_ascii=False, indent=2)
    try:
        staging.write_text(payload, encoding="utf-8")
        os.replace(staging, path)
    except BaseException:
        staging.unlink(missing_ok=True)
        raise
    return path


def load_release_manifest(path: Path | str) -> ReleaseManifest:
    """Load and validate a ReleaseManifest JSON file."""
    resolved = Path(path)
    if not resolved.is_file():
        raise ReleaseArtifactError(f"release manifest not found: {resolved}")
    try:
        raw = json.loads(resolved.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ReleaseArtifactError(f"invalid release manifest JSON {resolved}: {exc}") from exc
    return ReleaseManifest.from_dict(raw)


def verify_release_bundle(
    release_dir: Path | str,
    *,
    require_model: bool = False,
) -> ReleaseManifest:
    """Verify manifest.json and SHA-256 checksums of every declared artifact in release_dir."""
    root = Path(release_dir)
    manifest = load_release_manifest(root / MANIFEST_FILENAME)
    if require_model and manifest.model_artifact is None:
        raise ReleaseArtifactError("release manifest is missing required 'model' artifact")
    for info in manifest.artifacts.values():
        verify_artifact_file(root / info.filename, info)
    return manifest
