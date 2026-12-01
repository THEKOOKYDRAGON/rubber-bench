# Runner benchmark comparison

These results compare five **2-vCPU x86-64 runners** tested on 30 November 2026. Each column represents one runner job. Higher is better for every metric in the table.

| Metric | Monk CI | Checklane | Blacksmith | Avrea | GitHub `ubuntu-latest` |
| --- | ---: | ---: | ---: | ---: | ---: |
| **PassMark single-thread (million operations/s)** | 3,435.60 | **4,573.26** | 3,673.79 | 4,292.85 | 2,824.33 |
| **PassMark CPU Mark (overall score)** | 4,591.79 | **8,252.82** | 6,658.67 | 7,696.79 | 3,787.23 |
| Memory writes (MiB/s) | 31,561.06 | **42,472.35** | 32,896.59 | 38,443.67 | 32,059.82 |
| Sequential read (MB/s) | 371.32 | **32,844.94** | 5,918.89 | 10,042.17 | 212.85 |
| Sequential write (MB/s) | 371.97 | **12,613.81** | 1,885.40 | 8,908.04 | 139.74 |
| 4 KiB random read (IOPS) | 3,880 | **783,412** | 420,379 | 115,368 | 8,932 |
| 4 KiB random write (IOPS) | 3,874 | **797,014** | 329,457 | 95,556 | 8,536 |
| Fsync writes (syncs/s) | 789 | **109,086** | 56,610 | 36,373 | 6,924 |
| Download from Cloudflare (MB/s) | 81.55 | 76.85 | 77.63 | **152.96** | 141.56 |

## What the results show

- In these runs, Monk CI's single-thread result was **21.6% higher than GitHub's**, while Checklane's was **33.1% higher than Monk CI's**.
- Monk CI's overall CPU Mark was **21.2% higher than GitHub's**. Checklane's was **1.80× Monk CI's**. CPU Mark combines multiple CPU tests, including a single-thread test; it is not a pure multithread score.
- Checklane recorded much higher disk numbers: about **88× Monk CI's sequential read** and **202× its 4 KiB random read** in this test. These are measurements of the complete I/O path, not proven physical SSD speeds; see the test limitations below.
- Avrea had the highest download result in this set. This measures one download endpoint and depends on each runner's network path and location.

## Runner environments

CPU model and topology are what the guest OS reported; they do not establish how physical cores are allocated.

| Runner | Reported CPU | Guest topology | OS | fio |
| --- | --- | --- | --- | --- |
| Monk CI | AMD EPYC 9B45 | 1 core, 2 threads/core | Ubuntu 24.04.5 | 3.36 |
| Checklane | AMD Ryzen 9 9950X | 2 cores, 1 thread/core | Ubuntu 26.04.1 | 3.41 |
| Blacksmith | AMD EPYC | 2 cores, 1 thread/core | Ubuntu 24.04.4 | 3.36 |
| Avrea | AMD EPYC 4585PX | 2 cores, 1 thread/core | Ubuntu 26.04.1 | 3.41 |
| GitHub | AMD EPYC 9V74 | 1 core, 2 threads/core | Ubuntu 26.04.1 | 3.41 |

The Checklane artifact's folder is named `runner-benchmark-checkmate-2`; its recorded runner label is `checklane-2vcpu`. No Depot result was present in this directory when this comparison was created.

## Test details and limits

- **CPU:** PassMark PerformanceTest Linux 11.0.1004, one CPU suite run per runner, with two internal iterations, medium duration and two test processes (`-p 2 -i 2 -d 2 -r 1`). The single-thread value is `CPU_SINGLETHREAD`; CPU Mark is `SUMM_CPU`. One suite run per runner is not enough to establish run-to-run variation.
- **Other metrics:** medians of three samples within the same runner job, rather than three independent VMs. All artifacts record the same benchmark commit and PassMark archive checksum, but runner images, CPU models, fio versions, storage and network conditions differ. Avrea was measured in a separate workflow run.
- **Disk:** fio used a 1 GiB file in `RUNNER_TEMP`. Sequential and random tests used direct I/O at queue depth 16; the fsync test used buffered 4 KiB writes with one fsync per write at queue depth 1. Guest direct I/O bypasses the guest page cache but does not rule out caching elsewhere in the storage path. The unusually high Checklane read and IOPS figures could include host-side caching; the artifacts do not identify the backing storage or prove its physical performance. Fsync results can also depend on filesystem and storage durability settings.
- **Memory:** sysbench uses a 1 MiB buffer, which can fit in CPU cache; the number is not necessarily DRAM bandwidth. **Download:** 25 MB per sample from Cloudflare. MB is decimal; MiB is binary.
- Repeat the full workflow across fresh runner instances and use larger disk working sets, alongside actual CI build timings, before drawing performance or product conclusions.

## Source artifacts

- [Monk CI summary](runner-benchmark-monkCi-2/summary.json)
- [Checklane summary](runner-benchmark-checkmate-2/summary.json)
- [Blacksmith summary](runner-benchmark-blacksmith-2/summary.json)
- [Avrea summary](runner-benchmark-avrea-2/summary.json)
- [GitHub summary](runner-benchmark-ubuntu-latest/summary.json)
