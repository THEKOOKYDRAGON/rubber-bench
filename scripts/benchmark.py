#!/usr/bin/env python3
"""Run comparable Linux runner benchmarks and retain each raw measurement."""

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
from datetime import datetime, timezone


DOWNLOAD_BYTES = 25_000_000
DOWNLOAD_URL = f"https://speed.cloudflare.com/__down?bytes={DOWNLOAD_BYTES}"
SAMPLES = 3
METRICS = {
    "cpu_1": "CPU 1 thread (events/s)",
    "cpu_all": "CPU all threads (events/s)",
    "memory": "Memory writes (MiB/s)",
    "seq_read": "Sequential read (MB/s)",
    "seq_write": "Sequential write (MB/s)",
    "rand_read": "4 KiB random read (IOPS)",
    "rand_write": "4 KiB random write (IOPS)",
    "fsync": "fsync writes (syncs/s)",
    "download": "Download (MB/s)",
}


def cpu_rate(output):
    match = re.search(r"(?:events per second|events/s \(eps\)):\s*([\d.]+)", output)
    if not match:
        raise ValueError("sysbench CPU rate missing")
    return float(match.group(1))


def memory_rate(output):
    match = re.search(r"\(([\d.]+) MiB/sec\)", output)
    if not match:
        raise ValueError("sysbench memory throughput missing")
    return float(match.group(1))


def fio_rate(output, metric):
    job = json.loads(output)["jobs"][0]
    if job.get("error", 0):
        raise ValueError(f"fio reported error {job['error']}")
    if metric == "fsync":
        count = job["sync"]["total_ios"]
        seconds = job["write"]["runtime"] / 1000
        if count <= 0 or seconds <= 0:
            raise ValueError("fio did not report completed sync operations and runtime")
        return count / seconds
    direction = "read" if metric.endswith("read") else "write"
    value = job[direction]["bw_bytes"] / 1_000_000 if metric.startswith("seq_") else job[direction]["iops"]
    if value <= 0:
        raise ValueError(f"fio reported no I/O for {metric}")
    return value


def download_rate(output):
    size, seconds, speed, status = output.strip().split()
    if int(status) != 200 or int(float(size)) != DOWNLOAD_BYTES or float(seconds) <= 0:
        raise ValueError("download response was incomplete or unsuccessful")
    return float(speed) / 1_000_000


def executable(name):
    # Some images also have the unrelated Fiona CLI named fio in /usr/local/bin.
    system = Path("/usr/bin") / name
    result = str(system) if system.is_file() else shutil.which(name)
    if not result:
        raise RuntimeError(f"{name} not found")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument("--work-dir", required=True, type=Path)
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=False)
    raw = args.output_dir / "raw"
    raw.mkdir()
    summary = {"status": "running", "metrics": {}, "labels": METRICS, "metadata": {}}

    def save():
        (args.output_dir / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")

    def run(name, command):
        print(f"Running {name}", flush=True)
        result = subprocess.run(command, text=True, capture_output=True, check=False)
        (raw / f"{name}.stdout").write_text(result.stdout)
        (raw / f"{name}.stderr").write_text(result.stderr)
        (raw / f"{name}.command.json").write_text(json.dumps(command, indent=2) + "\n")
        if result.returncode:
            raise RuntimeError(f"{name} failed (exit {result.returncode}): {result.stderr[-1000:]}")
        return result.stdout

    def add(metric, value):
        if value <= 0:
            raise ValueError(f"{metric} produced a non-positive measurement")
        summary["metrics"].setdefault(metric, []).append(value)
        save()

    try:
        sysbench, fio, curl = (executable(x) for x in ("sysbench", "fio", "curl"))
        versions = {x: subprocess.check_output([program, "--version"], text=True).splitlines()[0] for x, program in (("sysbench", sysbench), ("fio", fio), ("curl", curl))}
        if not versions["fio"].startswith("fio-"):
            raise RuntimeError(f"Not the fio I/O tester: {versions['fio']}")
        threads = int(subprocess.check_output(["nproc"], text=True).strip())
        lscpu = subprocess.run(["lscpu"], capture_output=True, text=True, check=False).stdout
        summary["metadata"] = {
            "runner_label": os.getenv("BENCH_RUNNER_LABEL", "local"),
            "runner_name": os.getenv("RUNNER_NAME", ""),
            "started_utc": datetime.now(timezone.utc).isoformat(),
            "github_run_id": os.getenv("GITHUB_RUN_ID", ""),
            "github_sha": os.getenv("GITHUB_SHA", ""),
            "available_threads_nproc": threads,
            "kernel": " ".join(os.uname()),
            "lscpu": lscpu,
            "os_release": Path("/etc/os-release").read_text() if Path("/etc/os-release").is_file() else "",
            "work_filesystem": subprocess.run(["df", "-T", str(args.work_dir)], capture_output=True, text=True, check=False).stdout,
            "tools": versions,
            "download_url": DOWNLOAD_URL,
            "samples": SAMPLES,
        }
        (args.output_dir / "metadata.json").write_text(json.dumps(summary["metadata"], indent=2) + "\n")
        save()
        with tempfile.TemporaryDirectory(prefix="runner-bench-", dir=args.work_dir) as directory:
            filename = str(Path(directory) / "fio-data")
            for metric, nthreads in (("cpu_1", 1), ("cpu_all", threads)):
                common = [sysbench, "cpu", f"--threads={nthreads}", "--events=0", "--cpu-max-prime=20000"]
                for sample in range(1, SAMPLES + 1):
                    run(f"{metric}-{sample}-warmup", common + ["--time=2", "run"])
                    add(metric, cpu_rate(run(f"{metric}-{sample}", common + ["--time=10", "run"])))
            for sample in range(1, SAMPLES + 1):
                command = [sysbench, "memory", "--threads=1", "--events=0", "--time=10", "--memory-block-size=1M", "--memory-total-size=100G", "--memory-oper=write", "--memory-access-mode=seq", "--memory-scope=local", "run"]
                add("memory", memory_rate(run(f"memory-{sample}", command)))

            common = [f"--filename={filename}", "--size=1G", "--numjobs=1", "--group_reporting=1"]
            run("disk-prefill", [fio, "--output-format=json", "--name=prefill"] + common + ["--ioengine=libaio", "--direct=1", "--rw=write", "--bs=1M", "--iodepth=16", "--end_fsync=1"])
            disk_tests = [("seq_read", "read", "1M"), ("seq_write", "write", "1M"), ("rand_read", "randread", "4k"), ("rand_write", "randwrite", "4k"), ("fsync", "write", "4k")]
            for metric, operation, block in disk_tests:
                options = ["--ioengine=sync", "--direct=0", "--iodepth=1", "--fsync=1"] if metric == "fsync" else ["--ioengine=libaio", "--direct=1", "--iodepth=16"]
                command = [fio, "--output-format=json", f"--name={metric}"] + common + [f"--rw={operation}", f"--bs={block}", "--time_based=1", "--runtime=15", "--overwrite=1"] + options
                for sample in range(1, SAMPLES + 1):
                    add(metric, fio_rate(run(f"{metric}-{sample}", command), metric))

            for sample in range(1, SAMPLES + 1):
                command = [curl, "--fail", "--silent", "--show-error", "--location", "--max-time", "180", "--output", "/dev/null", "--write-out", "%{size_download} %{time_total} %{speed_download} %{http_code}\n", DOWNLOAD_URL]
                add("download", download_rate(run(f"download-{sample}", command)))
        summary["medians"] = {key: statistics.median(values) for key, values in summary["metrics"].items()}
        if set(summary["medians"]) != set(METRICS) or any(len(values) != SAMPLES for values in summary["metrics"].values()):
            raise ValueError("incomplete benchmark samples")
        summary["status"] = "complete"
        save()
    except Exception as exc:
        summary["status"] = "failed"
        summary["error"] = str(exc)
        save()
        print(f"Benchmark failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
