"""GitHub Releases verified artifact loader, local cache, and dev-override resolver (ADR-0006)."""

from __future__ import annotations

import json
import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol

import requests

from analysis.release_manifest import (
    DEFAULT_MODEL_FILENAME,
    MANIFEST_FILENAME,
    TEMPORARY_SUFFIX,
    ReleaseArtifactError,
    ReleaseManifest,
    load_release_manifest,
    validate_safe_token,
    verify_artifact_file,
    verify_release_bundle,
    write_release_manifest,
)
from project_config import GOLD_DUCKDB, GOLD_MODEL_PATH, RELEASE_CACHE_DIR, RELEASE_DIR

DUCKDB_ENV_VAR = "PTCG_DUCKDB_PATH"
MODEL_ENV_VAR = "PTCG_MODEL_PATH"
RELEASE_DIR_ENV_VAR = "PTCG_RELEASE_DIR"
RELEASE_REPO_ENV_VAR = "PTCG_RELEASE_REPO"
RELEASE_TAG_ENV_VAR = "PTCG_RELEASE_TAG"
RELEASE_CACHE_DIR_ENV_VAR = "PTCG_RELEASE_CACHE_DIR"
GITHUB_TOKEN_ENV_VAR = "GITHUB_TOKEN"

_DEFAULT_HTTP_TIMEOUT_SECONDS = 30.0
_DEFAULT_DOWNLOAD_TIMEOUT_SECONDS = 180.0

ReleaseSourceKind = Literal["local_override", "local_release", "github_release", "local_default"]


@dataclass(frozen=True, slots=True)
class RemoteReleaseAsset:
    """Single downloadable asset entry reported by a Release provider."""

    filename: str
    download_url: str


@dataclass(frozen=True, slots=True)
class RemoteReleaseMetadata:
    """Metadata describing one published GitHub Release and its downloadable assets."""

    tag_name: str
    assets: dict[str, RemoteReleaseAsset]


class ReleaseTransport(Protocol):
    """Transport abstraction for querying and downloading Release artifacts."""

    def fetch_release(self, repo: str, tag: str) -> RemoteReleaseMetadata: ...

    def download_bytes(self, url: str) -> bytes: ...

    def download_to_file(self, url: str, destination: Path) -> None: ...


class GitHubReleaseTransport:
    """HTTP transport backed by the GitHub Releases REST API."""

    def __init__(
        self,
        *,
        token: str | None = None,
        session: requests.Session | None = None,
        timeout: float = _DEFAULT_HTTP_TIMEOUT_SECONDS,
        download_timeout: float = _DEFAULT_DOWNLOAD_TIMEOUT_SECONDS,
    ) -> None:
        self._token = token
        self._session = session or requests.Session()
        self._timeout = timeout
        self._download_timeout = download_timeout

    def _headers(self, *, accept: str) -> dict[str, str]:
        headers = {
            "Accept": accept,
            "User-Agent": "ptcg-pocket-databrowser-release-loader",
        }
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        return headers

    def fetch_release(self, repo: str, tag: str) -> RemoteReleaseMetadata:
        clean_repo = repo.strip().strip("/")
        if not clean_repo or "/" not in clean_repo:
            raise ReleaseArtifactError(f"invalid GitHub repository identifier: {repo!r}")
        endpoint = (
            f"https://api.github.com/repos/{clean_repo}/releases/latest"
            if tag == "latest"
            else f"https://api.github.com/repos/{clean_repo}/releases/tags/{tag}"
        )
        try:
            response = self._session.get(
                endpoint,
                headers=self._headers(accept="application/vnd.github+json"),
                timeout=self._timeout,
            )
            response.raise_for_status()
            payload = response.json()
        except (requests.RequestException, ValueError) as exc:
            raise ReleaseArtifactError(
                f"failed to fetch GitHub Release metadata for {clean_repo} ({tag}): {exc}"
            ) from exc

        if not isinstance(payload, dict):
            raise ReleaseArtifactError("GitHub Release API response must be a JSON object")

        raw_tag = payload.get("tag_name")
        tag_name = str(raw_tag) if isinstance(raw_tag, str) and raw_tag else tag
        raw_assets = payload.get("assets")
        if not isinstance(raw_assets, list):
            raise ReleaseArtifactError("GitHub Release API response missing assets list")

        assets: dict[str, RemoteReleaseAsset] = {}
        for item in raw_assets:
            if not isinstance(item, dict):
                continue
            name = item.get("name")
            url = item.get("browser_download_url")
            if isinstance(name, str) and name and isinstance(url, str) and url:
                assets[name] = RemoteReleaseAsset(filename=name, download_url=url)
        return RemoteReleaseMetadata(tag_name=tag_name, assets=assets)

    def download_bytes(self, url: str) -> bytes:
        try:
            response = self._session.get(
                url,
                headers=self._headers(accept="application/octet-stream"),
                timeout=self._timeout,
            )
            response.raise_for_status()
            return response.content
        except requests.RequestException as exc:
            raise ReleaseArtifactError(f"failed to download {url}: {exc}") from exc

    def download_to_file(self, url: str, destination: Path) -> None:
        try:
            with self._session.get(
                url,
                headers=self._headers(accept="application/octet-stream"),
                stream=True,
                timeout=self._download_timeout,
            ) as response:
                response.raise_for_status()
                destination.parent.mkdir(parents=True, exist_ok=True)
                with destination.open("wb") as handle:
                    for chunk in response.iter_content(chunk_size=1024 * 1024):
                        if chunk:
                            handle.write(chunk)
        except (requests.RequestException, OSError) as exc:
            raise ReleaseArtifactError(f"failed to download release asset {url}: {exc}") from exc


@dataclass(frozen=True, slots=True)
class ResolvedRelease:
    """Resolved runtime paths and verified manifest metadata for AnalysisEngine."""

    source: ReleaseSourceKind
    duckdb_path: Path
    model_path: Path | None
    manifest: ReleaseManifest | None
    release_tag: str | None = None
    cache_hit: bool = False


def _validate_cache_version(version: str) -> str:
    return validate_safe_token(version, field_name="release_version")


def _load_verified_local_release(
    release_dir: Path,
    *,
    source: ReleaseSourceKind,
    require_model: bool,
) -> ResolvedRelease:
    manifest = verify_release_bundle(release_dir, require_model=require_model)
    return ResolvedRelease(
        source=source,
        duckdb_path=release_dir / manifest.duckdb_artifact.filename,
        model_path=(
            release_dir / manifest.model_artifact.filename
            if manifest.model_artifact is not None
            else None
        ),
        manifest=manifest,
        release_tag=manifest.release_version,
    )


def _parse_manifest_bytes(raw: bytes) -> ReleaseManifest:
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ReleaseArtifactError(f"invalid remote manifest.json: {exc}") from exc
    return ReleaseManifest.from_dict(data)


def _try_reuse_cached_release(
    version_dir: Path,
    remote_manifest: ReleaseManifest,
    *,
    require_model: bool,
) -> bool:
    manifest_file = version_dir / MANIFEST_FILENAME
    if not manifest_file.is_file():
        return False
    try:
        cached = verify_release_bundle(version_dir, require_model=require_model)
    except ReleaseArtifactError:
        return False
    return cached == remote_manifest


def sync_github_release(
    repo: str,
    cache_dir: Path,
    *,
    tag: str = "latest",
    transport: ReleaseTransport | None = None,
    require_model: bool = False,
) -> ResolvedRelease:
    """Download, verify SHA-256 checksums, and locally cache a verified GitHub Release."""
    active_transport = transport or GitHubReleaseTransport(
        token=os.environ.get(GITHUB_TOKEN_ENV_VAR) or None
    )
    release = active_transport.fetch_release(repo, tag)
    manifest_asset = release.assets.get(MANIFEST_FILENAME)
    if manifest_asset is None:
        raise ReleaseArtifactError(
            f"GitHub Release {release.tag_name!r} is missing required {MANIFEST_FILENAME}"
        )

    remote_manifest = _parse_manifest_bytes(
        active_transport.download_bytes(manifest_asset.download_url)
    )
    if require_model and remote_manifest.model_artifact is None:
        raise ReleaseArtifactError(
            f"GitHub Release {remote_manifest.release_version!r} has no 'model' artifact"
        )

    safe_version = _validate_cache_version(remote_manifest.release_version)
    version_dir = Path(cache_dir) / safe_version
    if _try_reuse_cached_release(version_dir, remote_manifest, require_model=require_model):
        return ResolvedRelease(
            source="github_release",
            duckdb_path=version_dir / remote_manifest.duckdb_artifact.filename,
            model_path=(
                version_dir / remote_manifest.model_artifact.filename
                if remote_manifest.model_artifact is not None
                else None
            ),
            manifest=remote_manifest,
            release_tag=release.tag_name,
            cache_hit=True,
        )

    version_dir.mkdir(parents=True, exist_ok=True)
    staged_pairs: list[tuple[Path, Path]] = []
    try:
        for artifact in remote_manifest.artifacts.values():
            remote_asset = release.assets.get(artifact.filename)
            if remote_asset is None:
                raise ReleaseArtifactError(
                    f"GitHub Release {release.tag_name!r} is missing artifact {artifact.filename!r}"
                )
            final_path = version_dir / artifact.filename
            tmp_path = version_dir / f"{artifact.filename}{TEMPORARY_SUFFIX}"
            staged_pairs.append((tmp_path, final_path))
            active_transport.download_to_file(remote_asset.download_url, tmp_path)
            verify_artifact_file(tmp_path, artifact)

        for tmp_path, final_path in staged_pairs:
            os.replace(tmp_path, final_path)
        write_release_manifest(remote_manifest, version_dir / MANIFEST_FILENAME)
        verified = verify_release_bundle(version_dir, require_model=require_model)
    except BaseException:
        for tmp_path, _ in staged_pairs:
            tmp_path.unlink(missing_ok=True)
        raise

    return ResolvedRelease(
        source="github_release",
        duckdb_path=version_dir / verified.duckdb_artifact.filename,
        model_path=(
            version_dir / verified.model_artifact.filename
            if verified.model_artifact is not None
            else None
        ),
        manifest=verified,
        release_tag=release.tag_name,
        cache_hit=False,
    )


def resolve_release_artifacts(
    *,
    env: Mapping[str, str] | None = None,
    transport: ReleaseTransport | None = None,
    require_model: bool = False,
) -> ResolvedRelease:
    """Resolve Gold DuckDB, optional ML model, and verified manifest by precedence.

    Precedence:
    1. ``PTCG_DUCKDB_PATH`` (direct local development override)
    2. ``PTCG_RELEASE_DIR`` (verified local Release bundle directory)
    3. ``PTCG_RELEASE_REPO`` (GitHub Releases download + local SHA-256 cache)
    4. Repository default (``data/release`` if verified manifest exists, else ``data/gold``)
    """
    source_env = os.environ if env is None else env

    raw_duckdb = source_env.get(DUCKDB_ENV_VAR, "").strip()
    raw_model = source_env.get(MODEL_ENV_VAR, "").strip()
    if raw_duckdb:
        duckdb_path = Path(raw_duckdb)
        model_path = Path(raw_model) if raw_model else duckdb_path.parent / DEFAULT_MODEL_FILENAME
        sibling_manifest_path = duckdb_path.parent / MANIFEST_FILENAME
        manifest: ReleaseManifest | None = None
        if sibling_manifest_path.is_file():
            candidate = load_release_manifest(sibling_manifest_path)
            if duckdb_path.name == candidate.duckdb_artifact.filename:
                verify_artifact_file(duckdb_path, candidate.duckdb_artifact)
                manifest = candidate
        return ResolvedRelease(
            source="local_override",
            duckdb_path=duckdb_path,
            model_path=model_path,
            manifest=manifest,
        )

    raw_release_dir = source_env.get(RELEASE_DIR_ENV_VAR, "").strip()
    if raw_release_dir:
        return _load_verified_local_release(
            Path(raw_release_dir),
            source="local_release",
            require_model=require_model,
        )

    raw_repo = source_env.get(RELEASE_REPO_ENV_VAR, "").strip()
    if raw_repo:
        tag = source_env.get(RELEASE_TAG_ENV_VAR, "").strip() or "latest"
        raw_cache = source_env.get(RELEASE_CACHE_DIR_ENV_VAR, "").strip()
        cache_dir = Path(raw_cache) if raw_cache else RELEASE_CACHE_DIR
        active_transport = transport or GitHubReleaseTransport(
            token=source_env.get(GITHUB_TOKEN_ENV_VAR, "").strip() or None
        )
        return sync_github_release(
            raw_repo,
            cache_dir,
            tag=tag,
            transport=active_transport,
            require_model=require_model,
        )

    if (RELEASE_DIR / MANIFEST_FILENAME).is_file():
        return _load_verified_local_release(
            RELEASE_DIR,
            source="local_default",
            require_model=require_model,
        )

    return ResolvedRelease(
        source="local_default",
        duckdb_path=GOLD_DUCKDB,
        model_path=Path(raw_model) if raw_model else GOLD_MODEL_PATH,
        manifest=None,
    )
