#!/usr/bin/env python3
"""Prepare a runner matrix and report per-job GitHub Actions allocation waits."""
import argparse
import json
import os
from collections import defaultdict
from datetime import datetime
from pathlib import Path
import statistics
import sys
import time
import urllib.error
import urllib.parse
import urllib.request


def make_matrix(labels_json, count_text, minutes_text):
    try:
        labels = json.loads(labels_json)
    except json.JSONDecodeError as exc:
        raise ValueError("Runner labels must be a JSON array of strings") from exc
    if not isinstance(labels, list) or not labels or any(
        not isinstance(label, str) or not label.strip() or label != label.strip() for label in labels
    ):
        raise ValueError("Provide a non-empty JSON array of non-empty, trimmed runner labels")
    if len(set(labels)) != len(labels):
        raise ValueError("Runner labels must be unique")
    try:
        count, minutes = int(count_text), int(minutes_text)
    except ValueError as exc:
        raise ValueError("Jobs per runner and observation minutes must be whole numbers") from exc
    if count < 1 or not 1 <= minutes <= 120:
        raise ValueError("Jobs per runner must be positive; observation minutes must be between 1 and 120")
    if len(labels) * count > 256:
        raise ValueError("GitHub Actions allows at most 256 jobs in one matrix")
    return {"include": [{"runner": label, "sample": sample} for label in labels for sample in range(1, count + 1)]}, minutes


def job_name(item):
    return f"Allocation / {item['runner']} / {item['sample']}"


def fetch_jobs(repository, run_id, attempt, token):
    base = f"https://api.github.com/repos/{repository}/actions/runs/{run_id}/attempts/{attempt}/jobs"
    result = []
    page = 1
    while True:
        request = urllib.request.Request(
            f"{base}?per_page=100&page={page}",
            headers={"Accept": "application/vnd.github+json", "Authorization": f"Bearer {token}",
                     "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "runner-allocation-comparison"},
        )
        with urllib.request.urlopen(request, timeout=30) as response:
            jobs = json.load(response)["jobs"]
        result.extend(jobs)
        if len(jobs) < 100:
            return result
        page += 1


def started(job):
    # GitHub can populate started_at for jobs that are still queued or were cancelled
    # without ever receiving a runner. Require evidence of execution as well.
    return bool(job.get("started_at")) and (
        job.get("status") == "in_progress"
        or any(step.get("started_at") for step in job.get("steps", []))
    )


def wait_seconds(job):
    if not started(job) or not job.get("created_at"):
        return None
    parse = lambda value: datetime.fromisoformat(value.replace("Z", "+00:00"))
    seconds = (parse(job["started_at"]) - parse(job["created_at"])).total_seconds()
    return seconds if seconds >= 0 else None


def collect(matrix, jobs):
    by_name = {job.get("name"): job for job in jobs}
    result = []
    for item in matrix["include"]:
        job = by_name.get(job_name(item))
        result.append({**item, "job_name": job_name(item), "status": job.get("status", "unknown") if job else "not found",
                       "conclusion": job.get("conclusion") if job else None,
                       "created_at": job.get("created_at") if job else None,
                       "started_at": job.get("started_at") if job and started(job) else None,
                       "allocation_seconds": wait_seconds(job) if job else None,
                       "url": job.get("html_url") if job else None})
    return result


def escape(value):
    return str(value).replace("|", "\\|").replace("\n", " ").replace("\r", " ")


def render(rows, timed_out, minutes):
    groups = defaultdict(list)
    for row in rows:
        groups[row["runner"]].append(row)
    lines = ["# Runner allocation comparison", "",
             "Allocation time is GitHub's job `started_at` minus `created_at`, in seconds. "
             "It includes GitHub scheduling and runner availability/provisioning; it is not an isolated VM provisioning time.", "",
             f"Observation window: up to {minutes} minutes after the reporter starts. " +
             ("The window ended before all jobs completed; pending jobs may still start later." if timed_out else "All observed jobs reached a terminal state."), "",
             "| Runner | Started / requested | Median (s) | Longest (s) |", "| --- | ---: | ---: | ---: |"]
    for label, group in groups.items():
        times = [row["allocation_seconds"] for row in group if row["allocation_seconds"] is not None]
        median = f"{statistics.median(times):g}" if times else "—"
        longest = f"{max(times):g}" if times else "—"
        lines.append(f"| {escape(label)} | {len(times)} / {len(group)} | {median} | {longest} |")
    for label, group in groups.items():
        lines += ["", f"## {escape(label)}", "", "| Job | Status | Conclusion | Created (UTC) | Started (UTC) | Allocation (s) |",
                  "| --- | --- | --- | --- | --- | ---: |"]
        for row in group:
            name = f"Job {row['sample']}"
            if row["url"]:
                name = f"[{name}]({row['url']})"
            duration = f"{row['allocation_seconds']:g}" if row["allocation_seconds"] is not None else "—"
            lines.append(f"| {name} | {escape(row['status'])} | {escape(row['conclusion'] or '—')} | "
                         f"{escape(row['created_at'] or '—')} | {escape(row['started_at'] or '—')} | {duration} |")
    lines += ["", "Jobs without a recorded start are shown as —, not zero. Jobs are submitted together; "
              "runner capacity and GitHub concurrency limits can affect the result. Timestamps have GitHub's reported precision.", ""]
    return "\n".join(lines)


def report(matrix, minutes, output_dir):
    token = os.environ["GH_TOKEN"]
    repository, run_id, attempt = (os.environ[key] for key in ("GITHUB_REPOSITORY", "GITHUB_RUN_ID", "GITHUB_RUN_ATTEMPT"))
    deadline = time.monotonic() + minutes * 60
    while True:
        jobs = fetch_jobs(repository, run_id, attempt, token)
        rows = collect(matrix, jobs)
        done = all(row["status"] == "completed" for row in rows)
        if done or time.monotonic() >= deadline:
            break
        remaining = deadline - time.monotonic()
        print(f"Observed {sum(row['status'] == 'completed' for row in rows)}/{len(rows)} completed jobs; checking again shortly.", flush=True)
        time.sleep(min(10, max(0, remaining)))
    text = render(rows, not done, minutes)
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "analysis.md").write_text(text, encoding="utf-8")
    (output_dir / "jobs.json").write_text(json.dumps({"observation_minutes": minutes, "timed_out": not done, "jobs": rows}, indent=2) + "\n", encoding="utf-8")
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as summary:
        summary.write(text)
    print(text)


def main():
    parser = argparse.ArgumentParser()
    subparsers = parser.add_subparsers(dest="command", required=True)
    subparsers.add_parser("prepare")
    report_parser = subparsers.add_parser("report")
    report_parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    try:
        if args.command == "prepare":
            matrix, minutes = make_matrix(os.environ["RUNNER_LABELS"], os.environ["JOBS_PER_RUNNER"], os.environ["OBSERVATION_MINUTES"])
            with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
                output.write(f"matrix={json.dumps(matrix, separators=(',', ':'))}\nobservation_minutes={minutes}\n")
        else:
            report(json.loads(os.environ["ALLOCATION_MATRIX"]), int(os.environ["OBSERVATION_MINUTES"]), args.output_dir)
    except (ValueError, KeyError, OSError, urllib.error.URLError) as exc:
        print(f"Allocation comparison failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
