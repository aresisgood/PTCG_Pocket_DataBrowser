"""dbt project manifest management and Dagster translator for PTCG Pocket."""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from dagster import AssetKey
from dagster_dbt import DagsterDbtTranslator

from project_config import DBT_PROJECT_DIR

_WATCHED_DBT_GLOBS = (
    "dbt_project.yml",
    "profiles.yml",
    "models/**/*.sql",
    "models/**/*.yml",
    "macros/**/*.sql",
    "tests/**/*.sql",
)


def resolve_dbt_executable() -> str:
    """Resolve the dbt executable inside the active Python environment."""
    candidate = Path(sys.executable).parent / ("dbt.exe" if os.name == "nt" else "dbt")
    if candidate.is_file():
        return str(candidate)
    return "dbt"


def _latest_dbt_source_mtime(project_dir: Path) -> float:
    latest = 0.0
    for pattern in _WATCHED_DBT_GLOBS:
        for path in project_dir.glob(pattern):
            if path.is_file():
                latest = max(latest, path.stat().st_mtime)
    return latest


def ensure_dbt_manifest(
    dbt_project_dir: Path = DBT_PROJECT_DIR,
    *,
    target_dir: Path | None = None,
) -> Path:
    """Ensure an up-to-date dbt manifest.json exists without relying on git-committed artifacts."""
    project_dir = Path(dbt_project_dir).resolve()
    resolved_target = (target_dir or (project_dir / "target")).resolve()
    manifest_path = resolved_target / "manifest.json"
    source_mtime = _latest_dbt_source_mtime(project_dir)

    if manifest_path.is_file() and manifest_path.stat().st_mtime >= source_mtime:
        return manifest_path

    resolved_target.mkdir(parents=True, exist_ok=True)
    log_dir = resolved_target / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    dbt_exe = resolve_dbt_executable()
    result = subprocess.run(
        [
            dbt_exe,
            "parse",
            "--project-dir",
            str(project_dir),
            "--profiles-dir",
            str(project_dir),
            "--target-path",
            str(resolved_target),
            "--log-path",
            str(log_dir),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0 or not manifest_path.is_file():
        raise RuntimeError(
            f"dbt parse failed (exit {result.returncode}):\n"
            f"STDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}"
        )
    return manifest_path


class PtcgDbtTranslator(DagsterDbtTranslator):
    """Map dbt sources to Bronze Dagster assets and organize models into layered groups."""

    def get_asset_key(self, dbt_resource_props: Mapping[str, Any]) -> AssetKey:
        if dbt_resource_props.get("resource_type") == "source":
            source_name = str(dbt_resource_props["source_name"])
            table_name = str(dbt_resource_props["name"])
            return AssetKey([source_name, table_name])
        return super().get_asset_key(dbt_resource_props)

    def get_group_name(self, dbt_resource_props: Mapping[str, Any]) -> str | None:
        fqn = dbt_resource_props.get("fqn")
        if isinstance(fqn, list) and len(fqn) >= 2:
            layer = str(fqn[1])
            if layer in {"staging", "intermediate", "marts"}:
                return f"dbt_{layer}"
        return super().get_group_name(dbt_resource_props)
