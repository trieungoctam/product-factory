"""Tests for factory-reviews (first-round PASS per lessons arm) and the lessons arm of factory-start.

No network: factory-start fetches from a local bare origin, with FACTORY_REPO naming the GitHub repo and a fake
`gh` answering the default branch. Run: python3 -m unittest discover -s scripts/tests
"""
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SCRIPTS))
import factory_reviews as fr  # noqa: E402

NOW = "20261206-235900"


def sh(*cmd, env=None, check=True):
    return subprocess.run(cmd, env=env, capture_output=True, text=True, check=check)


class FactoryReviews(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.runs = Path(self.tmp.name)
        self.pid = 100

    def tearDown(self):
        self.tmp.cleanup()

    def run_dir(self, when, prompt, answer, agent="codex", mode="read", wt="app"):
        self.pid += 1
        d = self.runs / f"{when}-{self.pid}-{agent}-{mode}-{wt}"
        d.mkdir()
        (d / "prompt.md").write_text(prompt)
        if answer is not None:
            (d / "last.md").write_text(answer)
        return d

    def report(self, *args):
        r = sh(str(SCRIPTS / "factory-reviews"), *args, "--runs", str(self.runs), "--now", NOW, "--json")
        return json.loads(r.stdout)

    def test_verdict_after_heading_and_bold(self):
        self.assertEqual(fr.verdict("# Review\n\n**PASS**\nok"), "PASS")
        self.assertEqual(fr.verdict("\n## Verdict\nBLOCK — two defects"), "BLOCK")
        self.assertIsNone(fr.verdict("I think this is fine.\nPASS"))
        self.assertIsNone(fr.verdict(""))

    def test_wilson_interval(self):
        lo, hi = fr.wilson(1, 7)
        self.assertAlmostEqual(lo, 0.0257, places=3)
        self.assertAlmostEqual(hi, 0.5131, places=3)
        self.assertEqual(fr.wilson(0, 0), (0.0, 0.0))
        lo, hi = fr.wilson(5, 5)
        self.assertEqual(hi, 1.0)

    def test_marker_groups_rounds_and_splits_arms(self):
        m = "Factory: key={k} round={r} lessons={a}\n\nIssue {k}: x\n"
        self.run_dir("20261206-100000", m.format(k="ENG-1", r=1, a="on"), "BLOCK\n- a.py:1 — empty input fails — guard")
        self.run_dir("20261206-101000", m.format(k="ENG-1", r=2, a="on"), "PASS\n")
        self.run_dir("20261206-102000", m.format(k="eng-2", r=1, a="on"), "PASS\n", wt="other")
        self.run_dir("20261206-103000", m.format(k="ENG-3", r=1, a="off"), "BLOCK\n1. README:3 — contrast 2.1 — darken")
        changes = {c["key"]: c for c in self.report("1")}
        self.assertEqual(set(changes), {"ENG-1", "ENG-2", "ENG-3"})
        self.assertEqual((changes["ENG-1"]["rounds"], changes["ENG-1"]["first_round"]), (2, "BLOCK"))
        self.assertEqual(changes["ENG-2"]["first_round"], "PASS")
        self.assertEqual(changes["ENG-3"]["arm"], "off")
        self.assertEqual(changes["ENG-3"]["classes"], {"display": 1})
        self.assertEqual(changes["ENG-1"]["classes"], {"code": 1})

    def test_legacy_runs_group_by_worktree_and_change_sentence(self):
        a = "You review.\n\nChange: redesign of the README. Acceptance: 1. renders.\n"
        b = "You review.\n\nChange: a new banner. Acceptance: 1. renders.\n"
        self.run_dir("20261206-000713", a, "BLOCK\n- x")
        self.run_dir("20261206-001053", a.replace("renders", "renders in dark"), "BLOCK\n- y")
        self.run_dir("20261206-002747", b, "PASS")
        self.run_dir("20261206-003000", a, "PASS", wt="elsewhere")
        changes = self.report("1")
        self.assertEqual(len(changes), 3)
        self.assertEqual([c["rounds"] for c in changes], [2, 1, 1])
        self.assertTrue(all(c["arm"] == "unknown" for c in changes))

    def test_skips_non_reviews_and_old_runs(self):
        self.run_dir("20261206-100000", "question", "The answer is 4.")
        self.run_dir("20261206-100100", "edit", "PASS", mode="edit")
        self.run_dir("20261206-100200", "no answer", None)
        self.run_dir("20261101-100000", "Change: old.", "PASS")
        self.assertEqual(self.report("1"), [])

    def test_table_reports_rate_and_interval(self):
        for i in range(7):
            self.run_dir(f"20261206-1{i}0000", f"Change: change {i}.", "PASS" if i == 0 else "BLOCK\n- f")
        r = sh(str(SCRIPTS / "factory-reviews"), "1", "--runs", str(self.runs), "--now", NOW)
        self.assertIn("| unknown | 7 | 1/7 | 14% | 3–51% | 0.9 |", r.stdout)


class LessonsArm(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = Path(self.tmp.name)
        bindir = t / "bin"
        bindir.mkdir()
        gh = bindir / "gh"
        gh.write_text("#!/bin/sh\necho main\n")
        gh.chmod(gh.stat().st_mode | stat.S_IEXEC)
        self.state = t / "state"
        self.env = {**os.environ, "PATH": f"{bindir}:{os.environ['PATH']}", "FACTORY_REPO": "acme/app",
                    "FACTORY_STATE_DIR": str(self.state), "FACTORY_SETUP": "true",
                    "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@invalid",
                    "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@invalid"}
        self.env.pop("FACTORY_LESSONS", None)
        src = t / "src"
        src.mkdir()
        sh("git", "-C", str(src), "init", "-q", "-b", "main", env=self.env)
        (src / "README.md").write_text("app\n")
        sh("git", "-C", str(src), "add", "-A", env=self.env)
        sh("git", "-C", str(src), "commit", "-q", "-m", "init", env=self.env)
        bare = t / "origin.git"
        sh("git", "clone", "-q", "--bare", str(src), str(bare), env=self.env)
        self.main = t / "app"
        sh("git", "clone", "-q", str(bare), str(self.main), env=self.env)

    def tearDown(self):
        self.tmp.cleanup()

    def start(self, key, lessons=None):
        env = dict(self.env)
        if lessons is not None:
            env["FACTORY_LESSONS"] = lessons
        return sh(str(SCRIPTS / "factory-start"), str(self.main), key, "claude", "fix", env=env, check=False)

    def test_forced_arm_is_printed_and_recorded(self):
        for key, arm in (("ENG-1", "on"), ("ENG-2", "off")):
            r = self.start(key, arm)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn(f"LESSONS={arm}", r.stdout)
            self.assertIn(f"lessons={arm}\n", (self.state / "arms" / key.lower()).read_text())

    def test_bad_value_refused_before_any_worktree(self):
        r = self.start("ENG-3", "maybe")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("FACTORY_LESSONS must be on or off", r.stderr)
        self.assertFalse((Path(f"{self.main}.wt") / "eng-3").exists())

    def test_random_assignment_uses_both_arms(self):
        arms = set()
        for i in range(16):
            r = self.start(f"ENG-{10 + i}")
            self.assertEqual(r.returncode, 0, r.stderr)
            arms.add(r.stdout.strip().splitlines()[-1])
        # 16 fair draws all landing in one arm has probability 2 * 2**-16.
        self.assertEqual(arms, {"LESSONS=on", "LESSONS=off"})


if __name__ == "__main__":
    unittest.main()
