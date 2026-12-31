"""Fail-Closed Release notes formatter and verification CLI for GitHub Releases."""

from __future__ import annotations

import argparse
from pathlib import Path

from analysis import (
    BenchmarkMethodMetrics,
    ReleaseManifest,
    format_timestamp_tw,
    verify_release_bundle,
)


def _format_date_tw(iso_date: str | None) -> str:
    if not iso_date:
        return "—"
    return iso_date.replace("-", "/")


def _format_size(size_bytes: int) -> str:
    if size_bytes >= 1024 * 1024:
        return f"{size_bytes / (1024 * 1024):.2f} MB"
    if size_bytes >= 1024:
        return f"{size_bytes / 1024:.1f} KB"
    return f"{size_bytes} B"


def _benchmark_row(label: str, metrics: BenchmarkMethodMetrics) -> str:
    auc_str = f"{metrics.auc:.3f}" if metrics.auc is not None else "—"
    return (
        f"| {label} | {auc_str} | {metrics.log_loss:.3f} | "
        f"{metrics.brier_score:.3f} | {metrics.accuracy:.3f} |"
    )


def format_release_notes(manifest: ReleaseManifest) -> str:
    """Format verified ReleaseManifest metadata as Markdown GitHub Release notes."""
    ds = manifest.dataset
    eras_text = ", ".join(f"`{era}`" for era in ds.format_eras) if ds.format_eras else "—"
    lines: list[str] = [
        f"# PTCG Pocket Meta Intelligence — `{manifest.release_version}`",
        "",
        "本版本已通過 Fail-Closed 品質閘門（per-set 卡池守衛、Pandera Bronze 驗證、"
        "`dbt build` 全套模型與資料測試、Time-based Split LightGBM 驗證與 SHA-256 校驗）。",
        "",
        "## 資料摘要",
        "",
        f"- **產生時間**：{format_timestamp_tw(manifest.generated_at)}",
        f"- **涵蓋 Eligible Tournament 區間**："
        f"{_format_date_tw(ds.date_start)} – {_format_date_tw(ds.date_end)}",
        f"- **Eligible Tournament**：{ds.eligible_tournaments:,} 場",
        f"- **Tournament Entry**：{ds.total_entries:,} 筆",
        f"- **Match**：{ds.total_matches:,} 場",
        f"- **卡池規模**：{ds.cards:,} 張 `Card`（{ds.card_prints:,} 張 `Card Print`）",
        f"- **涵蓋 Format Era**：{eras_text}"
        + (f"（最新：`{ds.latest_format_era_id}`）" if ds.latest_format_era_id else ""),
    ]

    if manifest.model is not None and manifest.model.benchmark is not None:
        bench = manifest.model.benchmark
        lines.extend(
            [
                "",
                "## Time-based Split 模型評估對照",
                "",
                f"- **訓練區間**：{_format_date_tw(bench.train_start_date)} – "
                f"{_format_date_tw(bench.train_end_date)}（{bench.n_train_matches:,} 場對局 / "
                f"{bench.n_train_tournaments:,} 場賽事）",
                f"- **測試區間**：{_format_date_tw(bench.test_start_date)} – "
                f"{_format_date_tw(bench.test_end_date)}（{bench.n_test_matches:,} 場對局 / "
                f"{bench.n_test_tournaments:,} 場賽事）",
                f"- **測試集未見原型對戰比例**：{bench.unseen_archetype_pair_fraction:.1%}",
                "",
                "| 方法 | AUC | Log-loss | Brier Score | Accuracy |",
                "| --- | ---: | ---: | ---: | ---: |",
                _benchmark_row("原始查表（Raw Lookup）", bench.raw_lookup),
                _benchmark_row("Empirical Bayes 校準查表", bench.empirical_bayes),
                _benchmark_row("線性基準（Logistic Regression）", bench.linear_baseline),
                _benchmark_row("對稱 LightGBM（含弱點交互特徵）", bench.lightgbm),
            ]
        )

    lines.extend(
        [
            "",
            "## 已驗證產物（SHA-256）",
            "",
            "| 產物 | 檔案名稱 | 大小 | SHA-256 |",
            "| --- | --- | ---: | --- |",
        ]
    )
    for key, info in sorted(manifest.artifacts.items()):
        lines.append(
            f"| `{key}` | `{info.filename}` | {_format_size(info.size_bytes)} | `{info.sha256}` |"
        )
    lines.append("")
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Verify a Release bundle Fail-Closed and generate Markdown Release notes."
    )
    parser.add_argument("--release-dir", default="data/release")
    parser.add_argument("--output", default=None, help="Optional output path for Markdown notes")
    args = parser.parse_args()

    manifest = verify_release_bundle(Path(args.release_dir), require_model=True)
    notes = format_release_notes(manifest)
    if args.output:
        output_path = Path(args.output)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(notes, encoding="utf-8")
        print(f"Release notes written -> {output_path}")
    else:
        print(notes)


if __name__ == "__main__":
    main()
