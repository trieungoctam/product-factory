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

    def test_reworked_issue_is_a_new_change_and_missing_round_one_is_left_out(self):
        m = "Factory: key=ENG-1 round={r} lessons={a}\n"
        self.run_dir("20261101-100000", m.format(r=1, a="on"), "BLOCK\n- a")      # before the window
        self.run_dir("20261206-090000", m.format(r=2, a="on"), "PASS")            # its round 2, in the window
        self.run_dir("20261206-100000", m.format(r=1, a="off"), "PASS", wt="eng-1")  # rework: new change
        self.run_dir("20261206-110000", m.format(r=1, a="on"), "BLOCK\n- b", wt="eng-1")  # rework again
        self.run_dir("20261206-120000", m.format(r=2, a="on"), "PASS", wt="eng-1")
        changes = self.report("1")
        self.assertEqual([(c["arm"], c["first_round"], c["rounds"]) for c in changes],
                         [("incomplete", None, 1), ("off", "PASS", 1), ("on", "BLOCK", 2)])
        r = sh(str(SCRIPTS / "factory-reviews"), "1", "--runs", str(self.runs), "--now", NOW)
        self.assertIn("Left out of the rate: 1 change(s)", r.stdout)
        self.assertNotIn("| incomplete |", r.stdout.split("Left out")[0])

    def test_reads_stdout_for_agents_other_than_codex(self):
        d = self.run_dir("20261206-100000", "Change: a.", None, agent="claude")
        (d / "stdout.txt").write_text("## Review\nPASS\n")
        c = self.run_dir("20261206-110000", "Change: b.", None, agent="codex")
        (c / "stdout.txt").write_text('{"type":"thread.started"}\nPASS\n')  # Codex events, not an answer
        self.assertEqual([(x["first_run"].split("-")[3], x["first_round"]) for x in self.report("1")],
                         [("claude", "PASS")])

    def test_findings_without_bullets_and_classes_per_change(self):
        answer = ("BLOCK\n\n`app.py:3` — fails on empty input — guard it\n"
                  "README.md:10 – contrast 2.1:1 — darken\n- a bullet about the source claim\nPlain prose.\n")
        self.run_dir("20261206-100000", "Factory: key=ENG-9 round=1 lessons=on\n", answer)
        c = self.report("1")[0]
        self.assertEqual(c["findings"], 3)
        self.assertEqual(c["classes"], {"code": 1, "display": 1, "claims": 1})
        r = sh(str(SCRIPTS / "factory-reviews"), "1", "--runs", str(self.runs), "--now", NOW)
        self.assertIn("| ENG-9 | on | 1 | BLOCK | 3 |", r.stdout)

    def test_findings_on_files_without_extension(self):
        answer = ("BLOCK\n\nDockerfile:7 — runs as root — add USER\n"
                  "skills/build/scripts/factory-start:18-20 — race — lock\nnot: a finding — prose\n"
                  "16:9 — screenshot aspect ratio\n12:30 — validation finished\n"
                  "Dockerfile:7 — only one separator\n"
                  "config:12 — threshold shown as 10 - 6\n"
                  "中文.脚本:7 — issue — fix\n")
        self.run_dir("20261206-100000", "Factory: key=ENG-8 round=1 lessons=off\n", answer)
        self.assertEqual(self.report("1")[0]["findings"], 3)

    def test_since_counts_from_the_launch_date(self):
        self.run_dir("20261206-100000", "Factory: key=ENG-1 round=1 lessons=off\n", "PASS")
        self.run_dir("20261207-100000", "Factory: key=ENG-2 round=1 lessons=on\n", "PASS")
        r = sh(str(SCRIPTS / "factory-reviews"), "--since", "2026-12-07", "--runs", str(self.runs),
               "--now", "20261208-000000", "--json")
        self.assertEqual([c["key"] for c in json.loads(r.stdout)], ["ENG-2"])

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
            self.assertIn(f" lessons={arm} branch=claude/{key.lower()}-fix\n",
                          (self.state / "arms" / key.lower()).read_text())
            wt = sh("git", "-C", str(self.main), "worktree", "list", "--porcelain").stdout
            path = [l.split(" ", 1)[1] for l in wt.splitlines() if l.endswith(key.lower())][0]
            gitdir = sh("git", "-C", path, "rev-parse", "--absolute-git-dir").stdout.strip()
            self.assertEqual(Path(gitdir, "factory-lessons").read_text(), f"{arm}\n")

    def test_bad_value_refused_before_any_worktree(self):
        r = self.start("ENG-3", "maybe")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("FACTORY_LESSONS must be on or off", r.stderr)
        self.assertFalse((Path(f"{self.main}.wt") / "eng-3").exists())

    def test_start_is_recorded_even_when_setup_fails(self):
        env = dict(self.env, FACTORY_SETUP="false", FACTORY_LESSONS="on")
        r = sh(str(SCRIPTS / "factory-start"), str(self.main), "ENG-4", "claude", "fix", env=env, check=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("setup failed", r.stderr)
        self.assertIn(" lessons=on branch=claude/eng-4-fix\n", (self.state / "arms" / "eng-4").read_text())

    def test_retry_of_the_same_issue_keeps_both_start_records(self):
        env = dict(self.env, FACTORY_SETUP="false", FACTORY_LESSONS="off")
        sh(str(SCRIPTS / "factory-start"), str(self.main), "ENG-5", "claude", "fix", env=env, check=False)
        sh("git", "-C", str(self.main), "worktree", "remove", "--force", f"{self.main}.wt/eng-5", env=self.env)
        sh("git", "-C", str(self.main), "branch", "-D", "claude/eng-5-fix", env=self.env)
        r = self.start("ENG-5", "on")
        self.assertEqual(r.returncode, 0, r.stderr)
        lines = (self.state / "arms" / "eng-5").read_text().splitlines()
        self.assertEqual([line.split(" ", 1)[1] for line in lines],
                         ["lessons=off branch=claude/eng-5-fix", "lessons=on branch=claude/eng-5-fix"])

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
