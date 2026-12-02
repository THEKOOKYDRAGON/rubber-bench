# Runner benchmarks

Compare Linux x86-64 GitHub Actions runners with the same CPU, memory, filesystem and download workloads. Each selected runner produces raw output and a JSON summary; a separate job puts the results side by side in the workflow summary. Results describe the whole runner environment, including its disk and network, not just the CPU.

## Run in GitHub Actions

1. Create a GitHub repository and push this directory to it. Enable GitHub Actions and register any self-hosted runners you want to test.
2. Open **Actions → Benchmark runners → Run workflow**. Enter a JSON array of single runner labels, for example `["ubuntu-latest", "your-runner-label"]`. Replace the example with your actual labels. Each label must select an eligible Linux runner. Runners without capacity can remain queued.
3. Open the **Compare results** job's summary for the side-by-side results. Download `runner-benchmark-*` artifacts for individual samples, the PassMark result YAML, tool output and machine metadata. Artifacts are retained for 30 days.

The benchmark jobs run concurrently; the comparison job uses a separate GitHub-hosted runner. If a job fails, its partial output is uploaded when available and excluded from the comparison. A queued job can delay the comparison until it finishes or is cancelled. The workflow is manual only and runs code from the selected branch on the runners you choose.

## Compare runner allocation times

Open **Actions → Runner allocation comparison → Run workflow** and enter:

- **Runner labels:** a JSON array such as `["monkci-ubuntu-24.04-2", "checklane-2vcpu", "blacksmith-2vcpu-ubuntu-2404", "ubuntu-latest"]`. Use labels available to your repository. Each entry is one runner label.
- **Jobs per runner:** for example, `5` launches five jobs for each label. The matrix is limited to 256 jobs in total.
- **Observation minutes:** how long the independent reporter waits for the jobs, from 1 to 120 minutes. The default is 10.

The **Analyze allocation times** job publishes every job's status, GitHub creation and start timestamps, and allocation time grouped by runner, plus a median and longest wait. Download the `allocation-report-attempt-*` artifact for `analysis.md` and `jobs.json`. If the observation window ends while jobs remain queued, the report shows them as pending; it does not cancel them, and they may start later. The workflow run itself remains active until those jobs finish or are cancelled. Cancelling the whole workflow can also stop the reporter before it publishes.

Allocation is measured as GitHub's job `started_at` minus `created_at`. This includes scheduling, available capacity and runner provisioning, not only VM creation. Jobs are submitted concurrently to test burst behavior; runner availability, account concurrency limits and rate limits may affect the numbers. Jobs on a label may be served by the same runner at different times. No provider is guaranteed to create one VM per job. The reporter uses a GitHub-hosted runner and requires the workflow token's `actions: read` permission. Jobs that never start are not counted as zero-second allocations.

## What is measured

The CPU results come from **one PassMark CPU suite run**, with two iterations per test and medium duration. Other values are medians of **three samples**. Workloads run sequentially within each job.

| Metric | Workload |
| --- | --- |
| CPU single-thread (million operations/s) | PassMark CPU Single Threaded, reported as `CPU_SINGLETHREAD`. |
| CPU Mark (overall score) | PassMark `SUMM_CPU`, combining several CPU tests including single-thread. This is not a pure all-threads score. |
| Memory (MiB/s) | sysbench sequential writes, one thread, 1 MiB block, 10-second limit or 100 GiB transferred, whichever comes first. The buffer can fit in CPU cache; this is not necessarily DRAM bandwidth. |
| Sequential read / write (MB/s) | fio direct I/O, 1 MiB blocks, queue depth 16, 15 seconds. |
| Random read / write (IOPS) | fio direct I/O, 4 KiB blocks, queue depth 16, 15 seconds. |
| fsync writes (syncs/s) | fio buffered 4 KiB writes, one `fsync` per write, 15 seconds; reports completed syncs divided by elapsed test time. |
| Download (MB/s) | curl downloads 25,000,000 bytes from Cloudflare's speed-test endpoint; time includes connection setup. |

Disk tests create and prefill a private **1 GiB** file in `RUNNER_TEMP`, reuse it for all disk samples, and remove it afterward. They never target a raw device. Time-based writes can write much more than 1 GiB and wear or incur charges on the underlying storage. Downloading consumes 75 MB per runner, plus network egress where applicable. Ensure the runner has enough free space and that testing load is acceptable, especially on shared self-hosted runners. Direct I/O must be supported on the runner's filesystem.

MB means 1,000,000 bytes; MiB means 1,048,576 bytes. Results vary with CPU allocation, storage, image, background load, region and network. `nproc` reflects available logical processors but may not represent a container's CPU quota. A 1 GiB test file may be served by storage caches. Match runner sizes and environments before comparing; inspect `metadata.json` and tool versions. This suite does not measure queue time or end-to-end CI performance. Download results describe the path to Cloudflare, not all network traffic. Repeat full workflow runs to assess variability.

CPU uses `-p <nproc> -i 2 -d 2 -r 1`, matching our earlier C4D test and the settings published by RunsOn. PassMark's `-r` autorun exports locally and does not upload scores. The workflow first tries PassMark's official Linux x86-64 download and falls back to a third-party archived copy if it is unavailable or has changed. The fallback is served over HTTP, so the workflow verifies the archive against the previously tested 11.0.1004 SHA-256 before extracting or running it. Setup fails if neither source supplies that exact archive. It extracts Ubuntu's legacy ncurses libraries into runner temporary storage for PassMark without changing system libraries. Old sysbench CPU results are not comparable to PassMark and are excluded by the current comparison script.

## Run locally on Ubuntu

```bash
sudo apt-get update
sudo apt-get install -y sysbench fio curl python3 util-linux
BENCH_RUNNER_LABEL=local PASSMARK_BIN=/path/to/PerformanceTest_Linux_x86-64 python3 scripts/benchmark.py --output-dir results/local --work-dir /tmp
python3 scripts/compare.py results
```

Install PassMark and its ncurses 5 compatibility libraries first; see the workflow's preparation step for the downloads and `LD_LIBRARY_PATH` setup. Use a fresh output directory per run. Do not run multiple benchmark processes on the same machine if you want comparable results. The scripts are designed for Ubuntu Linux x86-64; package versions are recorded and can differ between images. The CPU parameters match the earlier C4D CPU benchmark, but tool versions and conditions must also match for a fair comparison.

## References

- [sysbench](https://github.com/akopytov/sysbench) and its [memory test options](https://github.com/akopytov/sysbench/blob/master/tests/t/test_memory.t)
- [PassMark Linux FAQ](https://www.passmark.com/support/pt_linux_faq.php) and [RunsOn CPU test settings](https://runs-on.com/benchmarks/aws-ec2-instances/)
- [fio documentation](https://fio.readthedocs.io/en/master/fio_doc.html), including direct I/O and fsync behavior
- [Cloudflare speed-test engine](https://github.com/cloudflare/speedtest)
