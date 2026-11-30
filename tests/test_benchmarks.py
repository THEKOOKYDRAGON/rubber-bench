import json
import contextlib
import io
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import benchmark
import compare


class ParsingTests(unittest.TestCase):
    def test_cpu_sysbench_formats(self):
        self.assertEqual(benchmark.cpu_rate("events per second: 123.45"), 123.45)
        self.assertEqual(benchmark.cpu_rate("events/s (eps): 234.56"), 234.56)
        with self.assertRaises(ValueError):
            benchmark.cpu_rate("test failed")

    def test_memory(self):
        self.assertEqual(benchmark.memory_rate("100.00 MiB transferred (912.34 MiB/sec)"), 912.34)
        with self.assertRaises(ValueError):
            benchmark.memory_rate("no throughput")

    def test_fio_throughput_and_iops(self):
        result = json.dumps({"jobs": [{"error": 0, "read": {"bw_bytes": 120000000, "iops": 2345}, "write": {"bw_bytes": 210000000, "iops": 1234}}]})
        self.assertEqual(benchmark.fio_rate(result, "seq_read"), 120)
        self.assertEqual(benchmark.fio_rate(result, "seq_write"), 210)
        self.assertEqual(benchmark.fio_rate(result, "rand_read"), 2345)
        self.assertEqual(benchmark.fio_rate(result, "rand_write"), 1234)

    def test_fsync_uses_completed_syncs(self):
        result = json.dumps({"jobs": [{"error": 0, "write": {"runtime": 15000, "iops": 900}, "sync": {"total_ios": 3000}}]})
        self.assertEqual(benchmark.fio_rate(result, "fsync"), 200)
        result = json.dumps({"jobs": [{"error": 0, "write": {"runtime": 15000}, "sync": {"total_ios": 0}}]})
        with self.assertRaises(ValueError):
            benchmark.fio_rate(result, "fsync")

    def test_download_rejects_partial_and_wrong_status(self):
        self.assertEqual(benchmark.download_rate("25000000 2 12500000 200"), 12.5)
        for response in ("100 2 50 200", "25000000 2 12500000 404", "25000000 0 0 200"):
            with self.assertRaises(ValueError):
                benchmark.download_rate(response)

    def test_comparison_excludes_failed_runs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name, status in (("ok", "complete"), ("bad", "failed")):
                (root / name).mkdir()
                data = {"status": status, "error": "failed to measure", "medians": dict.fromkeys(benchmark.METRICS, 10), "metadata": {"runner_label": name, "available_threads_nproc": 4, "tools": {"sysbench": "sysbench 1.0", "fio": "fio-3"}}}
                (root / name / "summary.json").write_text(json.dumps(data))
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                self.assertEqual(compare.main(root), 0)
            self.assertIn("failed to measure", stdout.getvalue())
            self.assertIn("CPU 1 thread (events/s) | 10.00", stdout.getvalue())

    def test_end_to_end_orchestration_and_cleanup_with_fake_tools(self):
        def fake_run(command, **kwargs):
            binary = command[0]
            if binary == "lscpu" or binary == "df":
                output = "environment info"
            elif binary == "sysbench":
                output = "events per second: 100.0\n" if command[1] == "cpu" else "100 MiB transferred (200.0 MiB/sec)"
            elif binary == "fio":
                name = next(arg for arg in command if arg.startswith("--name="))
                self.assertLess(command.index(name), next(i for i, arg in enumerate(command) if arg.startswith("--filename=")))
                output = json.dumps({"jobs": [{"error": 0, "read": {"bw_bytes": 1000000, "iops": 2}, "write": {"bw_bytes": 3000000, "iops": 4, "runtime": 1000}, "sync": {"total_ios": 5}}]})
            else:
                output = "25000000 2 12500000 200"
            return subprocess.CompletedProcess(command, 0, output, "")

        def fake_check(command, **kwargs):
            return {"sysbench": "sysbench 1.0.20\n", "fio": "fio-3.33\n", "curl": "curl 8\n", "nproc": "4\n"}[command[0]]

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch.object(sys, "argv", ["benchmark.py", "--output-dir", str(root / "result"), "--work-dir", tmp]), patch.object(benchmark, "executable", side_effect=lambda x: x), patch.object(benchmark.subprocess, "run", side_effect=fake_run), patch.object(benchmark.subprocess, "check_output", side_effect=fake_check), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(benchmark.main(), 0)
            result = json.loads((root / "result" / "summary.json").read_text())
            self.assertEqual(result["status"], "complete")
            self.assertEqual(result["medians"]["fsync"], 5)
            self.assertTrue(all(len(values) == 3 for values in result["metrics"].values()))
            self.assertEqual(list(root.glob("runner-bench-*")), [])


if __name__ == "__main__":
    unittest.main()
