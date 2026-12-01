import contextlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import allocation


class AllocationTests(unittest.TestCase):
    def test_matrix_validation_and_expansion(self):
        matrix, minutes = allocation.make_matrix('["monkci-2", "ubuntu-latest"]', "2", "10")
        self.assertEqual(minutes, 10)
        self.assertEqual(matrix["include"], [
            {"runner": "monkci-2", "sample": 1}, {"runner": "monkci-2", "sample": 2},
            {"runner": "ubuntu-latest", "sample": 1}, {"runner": "ubuntu-latest", "sample": 2},
        ])
        for labels, count, duration in [('["a", "a"]', "1", "10"), ('[]', "1", "10"),
                                        ('["a"]', "257", "10"), ('["a"]', "1", "121"),
                                        ('["a"]', "0", "10"), ('oops', "1", "10")]:
            with self.subTest(labels=labels, count=count, duration=duration), self.assertRaises(ValueError):
                allocation.make_matrix(labels, count, duration)

    def test_collect_does_not_count_queued_or_cancelled_as_started(self):
        matrix, _ = allocation.make_matrix('["monkci-2"]', "4", "10")
        jobs = [
            {"name": "Allocation / monkci-2 / 1", "status": "completed", "conclusion": "success",
             "created_at": "2026-11-30T18:04:19Z", "started_at": "2026-11-30T18:04:26Z",
             "steps": [{"started_at": "2026-11-30T18:04:26Z"}], "html_url": "https://github.com/example/job/1"},
            {"name": "Allocation / monkci-2 / 2", "status": "queued", "created_at": "2026-11-30T18:04:19Z",
             "started_at": "2026-11-30T18:04:19Z", "steps": []},
            {"name": "Allocation / monkci-2 / 3", "status": "completed", "conclusion": "cancelled",
             "created_at": "2026-11-30T18:04:19Z", "started_at": "2026-11-30T18:04:19Z", "steps": []},
        ]
        rows = allocation.collect(matrix, jobs)
        self.assertEqual([row["allocation_seconds"] for row in rows], [7, None, None, None])
        self.assertIsNone(rows[1]["started_at"])
        self.assertEqual(rows[3]["status"], "not found")
        result = allocation.render(rows, True, 10)
        self.assertIn("| monkci-2 | 1 / 4 | 7 | 7 |", result)
        self.assertIn("[Job 1](https://github.com/example/job/1)", result)
        self.assertIn("pending jobs may still start later", result)

    def test_report_saves_grouped_results(self):
        matrix, _ = allocation.make_matrix('["a", "b"]', "1", "1")
        jobs = [{"name": f"Allocation / {label} / 1", "status": "completed", "conclusion": "success",
                 "created_at": "2026-11-30T18:04:19Z", "started_at": "2026-11-30T18:04:26Z",
                 "steps": [{"started_at": "2026-11-30T18:04:26Z"}]} for label in ("a", "b")]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env = {"GH_TOKEN": "test", "GITHUB_REPOSITORY": "owner/repo", "GITHUB_RUN_ID": "123",
                   "GITHUB_RUN_ATTEMPT": "1", "GITHUB_STEP_SUMMARY": str(root / "summary.md")}
            with patch.dict(os.environ, env), patch.object(allocation, "fetch_jobs", return_value=jobs), contextlib.redirect_stdout(io.StringIO()):
                allocation.report(matrix, 1, root / "results")
            result = json.loads((root / "results" / "jobs.json").read_text())
            self.assertFalse(result["timed_out"])
            self.assertEqual([item["allocation_seconds"] for item in result["jobs"]], [7, 7])
            self.assertIn("## a", (root / "summary.md").read_text())
            self.assertIn("## b", (root / "results" / "analysis.md").read_text())


if __name__ == "__main__":
    unittest.main()
