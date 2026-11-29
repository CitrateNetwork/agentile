"""scripts/eval/benchmark_harness.sh writes valid JSON in every git state.

Runs the real harness inside a throwaway copy of the skeleton (own git repo,
HOME and git config isolated) with no scenarios, and parses the result file.
A repository with no commits yet used to produce "HEAD\\nunknown" for the
commit, which is not valid inside a JSON string.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


class BenchmarkHarnessWritesValidJson(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="ag-bench-"))
        self.proj = self.tmp / "proj"
        home = self.tmp / "home"
        home.mkdir()
        self.env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "HOME": str(home),
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_AUTHOR_NAME": "t",
            "GIT_AUTHOR_EMAIL": "t@example.invalid",
            "GIT_COMMITTER_NAME": "t",
            "GIT_COMMITTER_EMAIL": "t@example.invalid",
            "LC_ALL": "C",
        }
        (self.proj / ".agentile").mkdir(parents=True)
        dst = self.proj / "scripts/eval"
        dst.mkdir(parents=True)
        shutil.copy2(REPO / "scripts/eval/benchmark_harness.sh", dst / "benchmark_harness.sh")
        self._git("init", "-q", "-b", "main")

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp)

    def _git(self, *args: str) -> str:
        return subprocess.run(["git", *args], cwd=self.proj, env=self.env, check=True,
                              capture_output=True, text=True).stdout

    def _run(self) -> dict:
        r = subprocess.run(["bash", str(self.proj / "scripts/eval/benchmark_harness.sh")],
                           cwd=self.proj, env=self.env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        latest = self.proj / "scripts/eval/baselines/latest.json"
        return json.loads(latest.read_text())

    def test_no_commits_yet(self) -> None:
        d = self._run()
        self.assertEqual(d["git_sha"], "unknown")
        self.assertEqual(d["git_branch"], "main")
        self.assertTrue(d["run_id"].endswith("_unknown"), d["run_id"])

    def test_on_a_branch(self) -> None:
        (self.proj / "f").write_text("x\n")
        self._git("add", "f")
        self._git("commit", "-q", "-m", "c")
        sha = self._git("rev-parse", "HEAD").strip()
        d = self._run()
        self.assertEqual(d["git_sha"], sha)
        self.assertEqual(d["git_branch"], "main")

    def test_detached_head(self) -> None:
        (self.proj / "f").write_text("x\n")
        self._git("add", "f")
        self._git("commit", "-q", "-m", "c")
        self._git("checkout", "-q", "--detach")
        d = self._run()
        self.assertEqual(d["git_branch"], "HEAD")

    def test_a_branch_name_with_a_quote(self) -> None:
        self._git("checkout", "-q", "-b", 'odd"name')
        d = self._run()
        self.assertEqual(d["git_branch"], 'odd"name')


if __name__ == "__main__":
    unittest.main()
