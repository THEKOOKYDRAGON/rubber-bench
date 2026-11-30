#!/usr/bin/env python3
"""Render successful benchmark artifacts as a Markdown comparison."""

import json
import os
from pathlib import Path
import sys

from benchmark import METRICS


def cell(value):
    return str(value).replace("|", "\\|").replace("\n", " ")


def main(root):
    completed, failed = [], []
    for path in sorted(Path(root).glob("*/summary.json")):
        try:
            data = json.loads(path.read_text())
            if data.get("status") == "complete" and all(k in data.get("medians", {}) for k in METRICS):
                completed.append(data)
            else:
                failed.append(f"{path.parent.name}: {data.get('error', 'incomplete')}")
        except (OSError, ValueError, TypeError) as exc:
            failed.append(f"{path.parent.name}: {exc}")
    print("## Runner benchmark comparison\n")
    result = os.getenv("BENCHMARK_JOB_RESULT")
    if result and result != "success":
        print(f"At least one benchmark job did not complete successfully (matrix status: {cell(result)}); some results may be missing.\n")
    if failed:
        print("Incomplete runs were excluded: " + "; ".join(cell(x) for x in failed) + ".\n")
    if not completed:
        print("No complete benchmark results were found. Check the benchmark jobs and their artifacts.")
        return 1
    print("PassMark: one CPU suite run with two internal iterations. Other metrics: median of three samples. Higher is better. See artifacts for raw results.\n")
    print("| Metric | " + " | ".join(cell(x["metadata"]["runner_label"]) for x in completed) + " |")
    print("| --- | " + " | ".join("---:" for _ in completed) + " |")
    for key, name in METRICS.items():
        print("| " + name + " | " + " | ".join(f"{x['medians'][key]:,.2f}" for x in completed) + " |")
    print("\n| Environment | " + " | ".join(cell(x["metadata"]["runner_label"]) for x in completed) + " |")
    print("| --- | " + " | ".join("---" for _ in completed) + " |")
    for name, getter in (("Available threads (nproc)", lambda m: m["available_threads_nproc"]), ("PassMark version", lambda m: m["tools"]["passmark"]), ("sysbench (memory)", lambda m: m["tools"]["sysbench"]), ("fio", lambda m: m["tools"]["fio"])):
        print("| " + name + " | " + " | ".join(cell(getter(x["metadata"])) for x in completed) + " |")
    print("\nRunner size, tool versions, storage, load and location can affect comparisons.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "results"))
