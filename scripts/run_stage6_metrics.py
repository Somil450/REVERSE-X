"""Stage 6 unified telemetry runner measuring runtime, CPU, memory, accuracy, and security."""

import asyncio
import json
import time
import tracemalloc
from pathlib import Path
from typing import Any

from benchmarks.runner import run_reversebench
from scripts.run_stage2_scare_eval import run_stage2_study
from scripts.verify_docker_sandbox import verify_docker_isolation
from scripts.verify_real_llm import verify_real_llm_tiers


async def collect_stage6_telemetry() -> dict[str, Any]:
    out_dir = Path("benchmarks/results")
    out_dir.mkdir(parents=True, exist_ok=True)

    tracemalloc.start()
    wall0 = time.perf_counter()
    cpu0 = time.process_time()

    rb = await run_reversebench(output_dir=out_dir, seeds=[11, 22, 33], budget=8)
    s2 = await run_stage2_study(out_dir / "stage2_scare_eval.json", budget=8)
    llm_res = await verify_real_llm_tiers(out_dir / "real_llm_verification.json")
    docker_res = verify_docker_isolation(out_dir / "docker_isolation_verification.json")

    cpu_sec = round(time.process_time() - cpu0, 3)
    wall_sec = round(time.perf_counter() - wall0, 3)
    cur_mem, peak_mem = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    telemetry = {
        "resource_usage": {
            "wall_time_sec": wall_sec,
            "cpu_time_sec": cpu_sec,
            "current_traced_mb": round(cur_mem / (1024 * 1024), 2),
            "peak_traced_mb": round(peak_mem / (1024 * 1024), 2),
        },
        "reversebench_overall": rb["summary"],
        "reversebench_eval_split": rb["split_summaries"]["eval"],
        "stage2_scare_comparison": s2["summary"],
        "llm_tiers": llm_res["tiers"],
        "docker_isolation_status": docker_res["status"],
    }
    (out_dir / "stage6_telemetry.json").write_text(
        json.dumps(telemetry, indent=2), encoding="utf-8"
    )
    print(
        f"STAGE_6_RESOURCES | wall={wall_sec}s | cpu={cpu_sec}s | "
        f"peak_traced_mb={telemetry['resource_usage']['peak_traced_mb']}MB"
    )
    return telemetry


if __name__ == "__main__":
    asyncio.run(collect_stage6_telemetry())
