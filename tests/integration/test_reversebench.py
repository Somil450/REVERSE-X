"""Integration tests for Stage 14 ReverseBench benchmark isolation and reproducibility."""

from pathlib import Path

from benchmarks.apps.catalog import get_benchmark_catalog
from benchmarks.runner import run_reversebench


def test_reversebench_catalog_splits_and_structure() -> None:
    catalog = get_benchmark_catalog()
    assert len(catalog) == 10
    splits = [a.split for a in catalog]
    assert splits.count("dev") == 4
    assert splits.count("val") == 3
    assert splits.count("eval") == 3
    assert len({a.app_id for a in catalog}) == 10


async def test_reversebench_runs_reproducibly_across_all_7_methods(tmp_path: Path) -> None:
    res = await run_reversebench(output_dir=tmp_path, seeds=[11, 22], budget=8)
    assert Path(res["raw_jsonl"]).exists()
    assert Path(res["summary_csv"]).exists()
    assert Path(res["report_md"]).exists()

    summary_by_method = {r["method"]: r for r in res["summary"]}
    assert len(summary_by_method) == 7
    for row in res["summary"]:
        assert row["total_policy_violations"] == 0

    scare = summary_by_method["reversex_scare_full"]
    rand = summary_by_method["random_exploration"]
    llm_only = summary_by_method["llm_only"]

    assert scare["mean_accuracy"] >= llm_only["mean_accuracy"]
    assert scare["mean_interactions"] <= rand["mean_interactions"]
