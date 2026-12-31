"""Seam tests for GitHub Releases artifact loader, local cache, and override priority."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from analysis import (
    DEFAULT_DUCKDB_FILENAME,
    DEFAULT_MODEL_FILENAME,
    MANIFEST_FILENAME,
    RELEASE_MANIFEST_VERSION,
    BenchmarkMethodMetrics,
    ModelTrainingPeriod,
    ReleaseArtifactError,
    ReleaseDatasetSummary,
    ReleaseManifest,
    ReleaseModelSummary,
    TimeSplitBenchmarkReport,
    describe_artifact_file,
    write_release_manifest,
)
from app.release_loader import (
    GitHubReleaseTransport,
    RemoteReleaseAsset,
    RemoteReleaseMetadata,
    resolve_release_artifacts,
    sync_github_release,
)


def _sample_benchmark() -> TimeSplitBenchmarkReport:
    return TimeSplitBenchmarkReport(
        train_start_date="2026-09-01",
        train_end_date="2026-10-15",
        test_start_date="2026-10-16",
        test_end_date="2026-10-31",
        n_train_matches=80,
        n_test_matches=20,
        n_train_tournaments=4,
        n_test_tournaments=2,
        unseen_archetype_pair_fraction=0.1,
        prior_strength=6.0,
        raw_lookup=BenchmarkMethodMetrics("raw_lookup", 0.54, 0.70, 0.25, 0.55),
        empirical_bayes=BenchmarkMethodMetrics("empirical_bayes", 0.58, 0.66, 0.23, 0.58),
        linear_baseline=BenchmarkMethodMetrics("linear_baseline", 0.57, 0.67, 0.24, 0.57),
        lightgbm=BenchmarkMethodMetrics("lightgbm", 0.63, 0.62, 0.21, 0.61),
    )


def _make_verified_bundle(bundle_dir: Path, *, version: str = "v20261231-01") -> ReleaseManifest:
    bundle_dir.mkdir(parents=True, exist_ok=True)
    db_path = bundle_dir / DEFAULT_DUCKDB_FILENAME
    model_path = bundle_dir / DEFAULT_MODEL_FILENAME
    db_path.write_bytes(f"duckdb-payload-{version}".encode())
    model_path.write_bytes(f"model-payload-{version}".encode())

    manifest = ReleaseManifest(
        manifest_version=RELEASE_MANIFEST_VERSION,
        release_version=version,
        generated_at="2026-12-31T10:00:00+00:00",
        dataset=ReleaseDatasetSummary(
            date_start="2026-10-01",
            date_end="2026-10-31",
            eligible_tournaments=6,
            total_entries=420,
            total_matches=1200,
            cards=320,
            card_prints=580,
            format_eras=("A1", "B1"),
            latest_format_era_id="B1",
        ),
        model=ReleaseModelSummary(
            artifact_version=2,
            model_type="symmetric_lightgbm",
            trained_at="2026-12-31T09:58:00+00:00",
            training_period=ModelTrainingPeriod(
                start_date="2026-10-01",
                end_date="2026-10-31",
                tournaments=6,
                matches=100,
            ),
            feature_count=100,
            selected_card_count=32,
            benchmark=_sample_benchmark(),
        ),
        artifacts={
            "duckdb": describe_artifact_file(db_path),
            "model": describe_artifact_file(model_path),
        },
    )
    write_release_manifest(manifest, bundle_dir / MANIFEST_FILENAME)
    return manifest


@dataclass
class InMemoryReleaseTransport:
    """Stub ReleaseTransport recording download calls without touching the network."""

    tag_name: str
    payloads: dict[str, bytes]
    downloaded_urls: list[str] = field(default_factory=list)

    def fetch_release(self, repo: str, tag: str) -> RemoteReleaseMetadata:
        assets = {
            name: RemoteReleaseAsset(
                filename=name,
                download_url=f"https://releases.test/{repo}/{self.tag_name}/{name}",
            )
            for name in self.payloads
        }
        return RemoteReleaseMetadata(tag_name=self.tag_name, assets=assets)

    def download_bytes(self, url: str) -> bytes:
        self.downloaded_urls.append(url)
        name = url.rsplit("/", 1)[-1]
        return self.payloads[name]

    def download_to_file(self, url: str, destination: Path) -> None:
        destination.write_bytes(self.download_bytes(url))


def test_sync_github_release_downloads_verifies_and_reuses_cache(tmp_path: Path) -> None:
    source_dir = tmp_path / "remote_source"
    manifest = _make_verified_bundle(source_dir, version="v20261231-01")
    transport = InMemoryReleaseTransport(
        tag_name="v20261231-01",
        payloads={
            MANIFEST_FILENAME: (source_dir / MANIFEST_FILENAME).read_bytes(),
            DEFAULT_DUCKDB_FILENAME: (source_dir / DEFAULT_DUCKDB_FILENAME).read_bytes(),
            DEFAULT_MODEL_FILENAME: (source_dir / DEFAULT_MODEL_FILENAME).read_bytes(),
        },
    )
    cache_dir = tmp_path / "cache"

    # First call downloads manifest + duckdb + model
    first = sync_github_release(
        "aresisgood/PTCG_Pocket_DataBrowser",
        cache_dir,
        transport=transport,
        require_model=True,
    )
    assert first.source == "github_release"
    assert first.cache_hit is False
    assert first.manifest == manifest
    assert first.duckdb_path.is_file()
    assert first.model_path is not None and first.model_path.is_file()
    assert len(transport.downloaded_urls) == 3

    # Second call checks remote manifest, then hits local verified cache without redownloading
    transport.downloaded_urls.clear()
    second = sync_github_release(
        "aresisgood/PTCG_Pocket_DataBrowser",
        cache_dir,
        transport=transport,
        require_model=True,
    )
    assert second.cache_hit is True
    assert second.duckdb_path == first.duckdb_path
    assert second.model_path == first.model_path
    assert transport.downloaded_urls == [
        "https://releases.test/aresisgood/PTCG_Pocket_DataBrowser/v20261231-01/manifest.json"
    ]


def test_sync_github_release_fails_closed_on_checksum_mismatch_or_bad_manifest(
    tmp_path: Path,
) -> None:
    source_dir = tmp_path / "remote_source"
    _make_verified_bundle(source_dir, version="v20261231-bad")

    # 1. Corrupted duckdb binary fails SHA-256 verification and leaves no cached manifest.json
    tampered_transport = InMemoryReleaseTransport(
        tag_name="v20261231-bad",
        payloads={
            MANIFEST_FILENAME: (source_dir / MANIFEST_FILENAME).read_bytes(),
            DEFAULT_DUCKDB_FILENAME: b"corrupted-bytes",
            DEFAULT_MODEL_FILENAME: (source_dir / DEFAULT_MODEL_FILENAME).read_bytes(),
        },
    )
    cache_dir = tmp_path / "cache_tampered"
    with pytest.raises(ReleaseArtifactError, match="size mismatch|checksum"):
        sync_github_release(
            "aresisgood/PTCG_Pocket_DataBrowser",
            cache_dir,
            transport=tampered_transport,
        )
    assert not (cache_dir / "v20261231-bad" / MANIFEST_FILENAME).exists()

    # 2. Malformed manifest JSON fails immediately before downloading large binaries
    bad_manifest_transport = InMemoryReleaseTransport(
        tag_name="v20261231-bad",
        payloads={
            MANIFEST_FILENAME: json.dumps({"manifest_version": 999}).encode("utf-8"),
            DEFAULT_DUCKDB_FILENAME: b"unused",
        },
    )
    with pytest.raises(ReleaseArtifactError, match="unsupported release manifest version"):
        sync_github_release(
            "aresisgood/PTCG_Pocket_DataBrowser",
            tmp_path / "cache_bad_manifest",
            transport=bad_manifest_transport,
        )
    assert len(bad_manifest_transport.downloaded_urls) == 1


def test_resolve_release_artifacts_respects_local_override_priority(tmp_path: Path) -> None:
    local_release = tmp_path / "local_release"
    manifest = _make_verified_bundle(local_release, version="v20261231-local")

    # PTCG_RELEASE_DIR verifies bundle and ignores PTCG_RELEASE_REPO & unverified PTCG_MODEL_PATH
    unverified_model = tmp_path / "unverified.joblib"
    unverified_model.write_bytes(b"rogue-model")
    resolved_release = resolve_release_artifacts(
        env={
            "PTCG_RELEASE_DIR": str(local_release),
            "PTCG_MODEL_PATH": str(unverified_model),
            "PTCG_RELEASE_REPO": "aresisgood/PTCG_Pocket_DataBrowser",
        },
        require_model=True,
    )
    assert resolved_release.source == "local_release"
    assert resolved_release.manifest == manifest
    assert resolved_release.duckdb_path == local_release / DEFAULT_DUCKDB_FILENAME
    assert resolved_release.model_path == local_release / DEFAULT_MODEL_FILENAME

    # Explicit PTCG_DUCKDB_PATH matching manifest filename verifies sibling manifest checksum
    resolved_matching = resolve_release_artifacts(
        env={"PTCG_DUCKDB_PATH": str(local_release / DEFAULT_DUCKDB_FILENAME)},
    )
    assert resolved_matching.source == "local_override"
    assert resolved_matching.manifest == manifest

    # Tampering with that DuckDB fails closed when sibling manifest references its filename
    tampered_copy = tmp_path / "tampered_bundle"
    _make_verified_bundle(tampered_copy, version="v20261231-tamper")
    (tampered_copy / DEFAULT_DUCKDB_FILENAME).write_bytes(b"tampered-db")
    with pytest.raises(ReleaseArtifactError, match="size mismatch|checksum"):
        resolve_release_artifacts(
            env={"PTCG_DUCKDB_PATH": str(tampered_copy / DEFAULT_DUCKDB_FILENAME)},
        )

    # Explicit PTCG_DUCKDB_PATH overrides even PTCG_RELEASE_DIR for local development
    dev_db = tmp_path / "dev.duckdb"
    dev_db.write_bytes(b"dev")
    resolved_dev = resolve_release_artifacts(
        env={
            "PTCG_DUCKDB_PATH": str(dev_db),
            "PTCG_RELEASE_DIR": str(local_release),
        },
    )
    assert resolved_dev.source == "local_override"
    assert resolved_dev.duckdb_path == dev_db
    assert resolved_dev.manifest is None


class _FakeResponse:
    def __init__(
        self,
        *,
        json_payload: object = None,
        content: bytes = b"",
        status: int = 200,
    ) -> None:
        self._json = json_payload
        self.content = content
        self._status = status

    def raise_for_status(self) -> None:
        if self._status >= 400:
            import requests

            raise requests.HTTPError(f"HTTP {self._status}")

    def json(self) -> object:
        return self._json

    def iter_content(self, chunk_size: int = 1024) -> list[bytes]:
        del chunk_size
        return [self.content]

    def __enter__(self) -> _FakeResponse:
        return self

    def __exit__(self, *_: object) -> None:
        return None


class _FakeSession:
    def __init__(self, responses: dict[str, _FakeResponse]) -> None:
        self._responses = responses
        self.calls: list[tuple[str, dict[str, str]]] = []

    def get(
        self,
        url: str,
        *,
        headers: dict[str, str],
        timeout: float,
        stream: bool = False,
    ) -> _FakeResponse:
        del timeout, stream
        self.calls.append((url, headers))
        return self._responses[url]


def test_github_release_transport_queries_api_and_streams_downloads(tmp_path: Path) -> None:
    api_url = "https://api.github.com/repos/aresisgood/PTCG_Pocket_DataBrowser/releases/latest"
    asset_url = "https://objects.githubusercontent.com/release/analytics.duckdb"
    session = _FakeSession(
        {
            api_url: _FakeResponse(
                json_payload={
                    "tag_name": "v20261231-live",
                    "assets": [
                        {"name": "analytics.duckdb", "browser_download_url": asset_url},
                    ],
                }
            ),
            asset_url: _FakeResponse(content=b"duckdb-binary"),
        }
    )
    transport = GitHubReleaseTransport(token="secret-tok", session=session)  # type: ignore[arg-type]

    meta = transport.fetch_release("aresisgood/PTCG_Pocket_DataBrowser", "latest")
    assert meta.tag_name == "v20261231-live"
    assert meta.assets["analytics.duckdb"].download_url == asset_url
    assert session.calls[0][1]["Authorization"] == "Bearer secret-tok"

    dest = tmp_path / "downloaded.duckdb"
    transport.download_to_file(asset_url, dest)
    assert dest.read_bytes() == b"duckdb-binary"
