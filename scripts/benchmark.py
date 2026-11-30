#!/usr/bin/env python3
"""Run comparable Linux runner benchmarks and retain each raw measurement."""

import argparse
import json
import os
from pathlib import Path
import re
import shlex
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
    "passmark_single": "PassMark CPU single-thread (million ops/s)",
    "passmark_cpu_mark": "PassMark CPU Mark (overall score)",
    "memory": "Memory writes (MiB/s)",
    "seq_read": "Sequential read (MB/s)",
    "seq_write": "Sequential write (MB/s)",
    "rand_read": "4 KiB random read (IOPS)",
    "rand_write": "4 KiB random write (IOPS)",
    "fsync": "fsync writes (syncs/s)",
    "download": "Download (MB/s)",
}


def passmark_results(output):
    if not re.search(r"(?m)^\s+Results Complete:\s*true\s*$", output):
        raise ValueError("PassMark CPU results are incomplete")
    values = {}
    for metric, field in (("passmark_single", "CPU_SINGLETHREAD"), ("passmark_cpu_mark", "SUMM_CPU")):
        match = re.search(rf"(?m)^\s+{field}:\s*([0-9]+(?:\.[0-9]+)?)\s*$", output)
        if not match or float(match.group(1)) <= 0:
            raise ValueError(f"PassMark result {field} missing or invalid")
        values[metric] = float(match.group(1))
    return values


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
    parser.add_argument("--passmark-bin", default=os.getenv("PASSMARK_BIN"), type=Path, required=not os.getenv("PASSMARK_BIN"))
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=False)
    raw = args.output_dir / "raw"
    raw.mkdir()
    summary = {"status": "running", "metrics": {}, "labels": METRICS, "metadata": {}}

    def save():
        (args.output_dir / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")

    def run(name, command, cwd=None, env=None):
        print(f"Running {name}", flush=True)
        result = subprocess.run(command, text=True, capture_output=True, check=False, cwd=cwd, env=env)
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
        passmark = args.passmark_bin.resolve(strict=True)
        script = executable("script")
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
            "passmark_suite_runs": 1,
            "passmark_iterations": 2,
            "passmark_archive_sha256": "dab991f957373a5cfaa1e1b212a882bbb4d0fb85abaa22fc7694e8bd9dc070ad",
        }
        (args.output_dir / "metadata.json").write_text(json.dumps(summary["metadata"], indent=2) + "\n")
        save()
        with tempfile.TemporaryDirectory(prefix="runner-bench-", dir=args.work_dir) as directory:
            filename = str(Path(directory) / "fio-data")
            passmark_command = [str(passmark), "-p", str(threads), "-i", "2", "-d", "2", "-r", "1"]
            terminal_env = dict(os.environ, TERM="xterm")
            run("passmark-cpu", [script, "-q", "-e", "-c", shlex.join(passmark_command), "/dev/null"], cwd=directory, env=terminal_env)
            result_file = Path(directory) / "results_cpu.yml"
            result_text = result_file.read_text()
            (raw / "passmark-results_cpu.yml").write_text(result_text)
            for metric, value in passmark_results(result_text).items():
                add(metric, value)
            version_fields = [re.search(rf"(?m)^  {part}:\s*(\d+)\s*$", result_text) for part in ("Major", "Minor", "Build")]
            if not all(version_fields):
                raise ValueError("PassMark version missing from results")
            versions["passmark"] = ".".join(match.group(1) for match in version_fields)
            (args.output_dir / "metadata.json").write_text(json.dumps(summary["metadata"], indent=2) + "\n")
            save()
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
        if set(summary["medians"]) != set(METRICS) or any(len(values) != (1 if key.startswith("passmark_") else SAMPLES) for key, values in summary["metrics"].items()):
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
