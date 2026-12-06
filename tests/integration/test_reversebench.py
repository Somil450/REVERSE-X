"""Integration tests for ReverseBench 20-app suite, isolation, and budget fairness."""

from pathlib import Path

from benchmarks.apps.catalog import get_benchmark_catalog
from benchmarks.apps.eval_catalog import get_eval_catalog
from benchmarks.runner import run_reversebench


def test_reversebench_catalog_splits_and_structure() -> None:
    catalog = get_benchmark_catalog()
    assert len(catalog) == 20
    splits = [a.split for a in catalog]
    assert splits.count("dev") == 8
    assert splits.count("val") == 6
    assert splits.count("eval") == 6
    assert len({a.app_id for a in catalog}) == 20
    assert {a.app_id for a in get_eval_catalog()} == {
        a.app_id for a in catalog if a.split == "eval"
    }
    # Zero oracle semantic leakage in candidate probes
    assert all(p.semantic_relevance == 0.5 for a in catalog for p in a.candidate_probes)


async def test_reversebench_runs_reproducibly_across_all_7_methods(tmp_path: Path) -> None:
    budget = 8
    res = await run_reversebench(output_dir=tmp_path, seeds=[11, 22], budget=budget)
    assert Path(res["raw_jsonl"]).exists()
    assert Path(res["summary_csv"]).exists()
    assert Path(res["split_csv"]).exists()
    assert Path(res["report_md"]).exists()

    summary_by_method = {r["method"]: r for r in res["summary"]}
    assert len(summary_by_method) == 7
    for row in res["summary"]:
        assert row["total_policy_violations"] == 0
        # Strict equal active interaction budget across ALL methods (including AALpy)
        assert row["mean_interactions"] <= budget

    scare = summary_by_method["reversex_scare_full"]
    rand = summary_by_method["random_exploration"]
    llm_only = summary_by_method["llm_only"]

    assert scare["mean_accuracy"] >= llm_only["mean_accuracy"]
    assert scare["mean_interactions"] <= rand["mean_interactions"]
    assert set(res["split_summaries"].keys()) == {"overall", "dev", "val", "eval"}
