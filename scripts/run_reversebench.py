"""CLI entrypoint to run the full reproducible ReverseBench evaluation."""

import asyncio
from pathlib import Path

from benchmarks.runner import run_reversebench


def main() -> None:
    results = asyncio.run(
        run_reversebench(
            output_dir=Path("benchmarks/results"),
            seeds=[11, 22, 33],
            budget=8,
        )
    )
    print("ReverseBench completed:", results["report_md"])
    for row in results["summary"]:
        print(
            f"  {row['method']:22s} | acc={row['mean_accuracy']:.4f} "
            f"| interactions={row['mean_interactions']:.2f} "
            f"| time={row['mean_wall_time_ms']:.1f}ms"
        )


if __name__ == "__main__":
    main()
