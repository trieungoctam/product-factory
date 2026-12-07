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
from datetime import datetime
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
        self.runs = Path(self.tmp.name) / "runs"
        self.runs.mkdir()
        self.state = Path(self.tmp.name) / "state"  # empty unless a test writes start records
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

    def cli(self, *args, now=NOW, **env):
        return sh(str(SCRIPTS / "factory-reviews"), *args, "--runs", str(self.runs), "--state", str(self.state),
                  "--now", now, env={**os.environ, "AGENT_RUN_LOG_DAYS": "120", **env})

    def report(self, *args, now=NOW):
        return json.loads(self.cli(*args, "--json", now=now).stdout)

    def exp(self, since="2026-12-07", **env):
        return json.loads(self.cli("--since", since, "--json", "--experiment", now="20261208-000000", **env).stdout)

    def record(self, key, *lines):
        d = self.state / "arms"
        d.mkdir(parents=True, exist_ok=True)
        (d / key).write_text("".join(line + "\n" for line in lines))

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
        r = self.cli("1")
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
        r = self.cli("1")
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
        changes = self.report("--since", "2026-12-07", now="20261208-000000")
        self.assertEqual([c["key"] for c in changes], ["ENG-2"])  # --json stays a list of changes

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
        r = self.cli("1")
        self.assertIn("| unknown | 7 | 1/7 | 14% | 3–51% | 0.9 |", r.stdout)

    def test_arm_comes_from_the_first_start_record_not_the_prompt(self):
        self.record("eng-1", "started=2026-12-06T01:00:00Z lessons=on forced=no branch=claude/eng-1-x",
                    "started=2026-12-06T02:00:00Z lessons=off forced=no branch=claude/eng-1-x")
        self.record("eng-2", "started=2026-12-06T01:00:00Z lessons=off forced=no branch=claude/eng-2-x")
        self.run_dir("20261206-100000", "Factory: key=ENG-1 round=1\n", "PASS")
        self.run_dir("20261206-101000", "Factory: key=ENG-2 round=1 lessons=on\n", "PASS")  # old marker
        self.run_dir("20261206-102000", "Factory: key=ENG-3 round=1\n", "PASS")  # no record
        arms = {c["key"]: c["arm"] for c in self.report("1")}
        self.assertEqual(arms, {"ENG-1": "on", "ENG-2": "off", "ENG-3": "unknown"})

    def test_first_format_record_is_read(self):
        self.record("eng-1", "lessons=on", "branch=claude/eng-1-x", "started=2026-12-06T01:00:00Z")
        self.run_dir("20261206-100000", "Factory: key=ENG-1 round=1\n", "PASS")
        self.assertEqual(self.report("1")[0]["arm"], "on")

    def test_experiment_counts_every_eligible_key_by_intention_to_treat(self):
        rec = "started=2026-12-07T{h}:00:00Z lessons={a} forced={f} branch=claude/{k}-x"
        self.record("eng-1", rec.format(h="01", a="on", f="no", k="eng-1"))                # reviewed, PASS
        self.record("eng-2", rec.format(h="02", a="on", f="no", k="eng-2"))                # never reviewed
        self.record("eng-3", rec.format(h="03", a="off", f="no", k="eng-3"),
                    rec.format(h="05", a="on", f="no", k="eng-3"))                         # retry, other arm
        self.record("eng-4", rec.format(h="04", a="on", f="yes", k="eng-4"))               # forced
        self.record("eng-5", "started=2026-12-05T01:00:00Z lessons=on forced=no branch=b")  # before launch
        self.record("eng-6", "started=2026-12-07T06:00:00Z lessons=off branch=b")          # no forced field
        m = "Factory: key={k} round={r}\n"
        self.run_dir("20261207-100000", m.format(k="ENG-1", r=1), "PASS")
        self.run_dir("20261207-110000", m.format(k="ENG-3", r=1), "BLOCK\n- a")
        self.run_dir("20261207-120000", m.format(k="ENG-3", r=2), "PASS")
        self.run_dir("20261207-130000", m.format(k="ENG-3", r=1), "PASS")  # rework: a later change
        self.run_dir("20261207-140000", m.format(k="ENG-4", r=1), "PASS")
        exp = self.exp()
        self.assertEqual({k["key"]: (k["arm"], k["first_round"]) for k in exp["keys"]},
                         {"eng-1": ("on", "PASS"), "eng-2": ("on", None), "eng-3": ("off", "BLOCK")})
        self.assertEqual(exp["arms"]["on"]["eligible"], 2)
        self.assertEqual((exp["arms"]["on"]["reached_round1"], exp["arms"]["on"]["pass"]), (1, 1))
        self.assertEqual((exp["arms"]["off"]["eligible"], exp["arms"]["off"]["pass"]), (1, 0))
        self.assertEqual(exp["deviations"], [{"key": "eng-3", "arms": ["off", "on"]}])
        self.assertEqual([e["key"] for e in exp["excluded"]], ["eng-4", "eng-6"])
        out = self.cli("--since", "2026-12-07", now="20261208-000000").stdout
        self.assertIn("| on | 2 | 1/2 | 1/2 | 50% |", out)
        self.assertIn("Deviations (a retry with another arm; counted in the first arm): eng-3 off/on", out)

    def test_writer_time_sums_work_runs_of_the_key(self):
        self.record("eng-1", "started=2026-12-07T01:00:00Z lessons=on forced=no branch=b")
        self.record("eng-2", "started=2026-12-07T01:00:00Z lessons=on forced=no branch=b")
        self.record("eng-3", "started=2026-12-07T01:00:00Z lessons=off forced=no branch=b")

        def work(when, wt, minutes):
            d = self.run_dir(when, "do it", None, agent="claude", mode="work", wt=wt)
            (d / "stdout.txt").write_text("report")
            t = datetime.strptime(when, "%Y%m%d-%H%M%S").timestamp() + minutes * 60
            for f in d.iterdir():
                os.utime(f, (t, t))
            os.utime(d, (t, t))  # the folder too: its mtime is when agent-run finished

        work("20261207-100000", "eng-1", 10)
        work("20261207-120000", "eng-1", 5)   # a second round of the same worker
        work("20261207-100000", "eng-2", 30)
        work("20261207-100000", "eng-3", 12)
        work("20261207-100000", "other", 99)  # not a key of the experiment
        exp = self.exp()
        self.assertEqual({k["key"]: k["writer_minutes"] for k in exp["keys"]},
                         {"eng-1": 15.0, "eng-2": 30.0, "eng-3": 12.0})
        self.assertEqual(exp["arms"]["on"]["writer_minutes_median"], 22.5)
        self.assertEqual(exp["arms"]["off"]["writer_minutes_median"], 12.0)

    def test_appended_start_after_a_first_format_record_keeps_the_first_arm(self):
        text = ("lessons=on\nbranch=claude/eng-1-x\nstarted=2026-12-07T01:00:00Z\n"
                "started=2026-12-07T05:00:00Z lessons=off forced=no branch=claude/eng-1-x\n")
        self.assertEqual([r["lessons"] for r in fr.parse_records(text)], ["on", "off"])
        self.record("eng-1", *text.splitlines())
        self.run_dir("20261207-100000", "Factory: key=ENG-1 round=1\n", "PASS")
        self.assertEqual(self.report("1", now="20261208-000000")[0]["arm"], "on")
        exp = self.exp()
        self.assertEqual(exp["keys"], [])  # its first record has no forced field: not eligible
        self.assertEqual(exp["excluded"], [{"key": "eng-1", "why": "forced=missing"}])

    def test_launch_day_is_local_time(self):
        # Ho Chi Minh City is UTC+7: 18:00Z on the 6th is 01:00 on the 7th, 16:59:59Z is 23:59:59 on the 6th.
        self.record("eng-1", "started=2026-12-06T18:00:00Z lessons=on forced=no branch=b")
        self.record("eng-2", "started=2026-12-06T16:59:59Z lessons=on forced=no branch=b")
        exp = self.exp(TZ="Asia/Ho_Chi_Minh")
        self.assertEqual([k["key"] for k in exp["keys"]], ["eng-1"])

    def test_first_valid_round_one_decides_after_an_incomplete_group(self):
        self.record("eng-1", "started=2026-12-07T01:00:00Z lessons=on forced=no branch=b")
        self.run_dir("20261207-100000", "Factory: key=ENG-1 round=2\n", "BLOCK\n- a")  # no round 1 on disk
        self.run_dir("20261207-110000", "Factory: key=ENG-1 round=1\n", "PASS")
        exp = self.exp()
        self.assertEqual((exp["keys"][0]["reached_round1"], exp["keys"][0]["first_round"]), (True, "PASS"))

    def test_silent_run_ends_when_its_folder_last_changed(self):
        self.record("eng-1", "started=2026-12-07T01:00:00Z lessons=off forced=no branch=b")
        d = self.run_dir("20261207-100000", "do it", None, agent="claude", mode="work", wt="eng-1")
        start = datetime.strptime("20261207-100000", "%Y%m%d-%H%M%S").timestamp()
        for f in d.iterdir():
            os.utime(f, (start, start))
        os.utime(d, (start + 20 * 60, start + 20 * 60))  # agent-run removed stdin.txt at exit
        self.assertEqual(self.exp()["keys"][0]["writer_minutes"], 20.0)

    def test_round_one_that_mentions_the_lessons_is_flagged(self):
        self.record("eng-1", "started=2026-12-07T01:00:00Z lessons=on forced=no branch=b")
        self.record("eng-2", "started=2026-12-07T01:00:00Z lessons=off forced=no branch=b")
        self.run_dir("20261207-100000", "Factory: key=ENG-1 round=1\n", "PASS\nThe Pre-review shows L2 done.")
        self.run_dir("20261207-110000", "Factory: key=ENG-2 round=1\n", "PASS\nTests cover the empty input.")
        self.assertEqual(self.exp()["mentions_arm"], ["eng-1"])

    def test_timed_out_review_is_not_a_verdict(self):
        self.record("eng-1", "started=2026-12-07T01:00:00Z lessons=off forced=no branch=b")
        d = self.run_dir("20261207-100000", "Factory: key=ENG-1 round=1\n", "PASS")
        (d / "stderr.txt").write_text("partial\ntimed out after 1800s")
        self.run_dir("20261207-110000", "Factory: key=ENG-1 round=1\n", "BLOCK\n- a")  # the rerun
        self.assertEqual(self.exp()["keys"][0]["first_round"], "BLOCK")

    def test_lessons_line_in_an_answer_is_flagged(self):
        self.record("eng-1", "started=2026-12-07T01:00:00Z lessons=off forced=no branch=b")
        self.run_dir("20261207-100000", "Factory: key=ENG-1 round=1\n", "PASS\nThe PR says Lessons: off.")
        self.assertEqual(self.exp()["mentions_arm"], ["eng-1"])

    def test_warns_when_agent_run_would_delete_the_logs(self):
        out = self.cli("--since", "2026-12-07", now="20261208-000000", AGENT_RUN_LOG_DAYS="14").stdout
        self.assertIn("Warning: AGENT_RUN_LOG_DAYS is 14 here", out)
        self.assertNotIn("Warning:", self.cli("--since", "2026-12-07", now="20261208-000000").stdout)

    def test_review_prompt_does_not_carry_the_arm(self):
        template = (SCRIPTS.parent / "templates" / "review-prompt.md").read_text()
        self.assertIn("Factory: key=<KEY> round=", template)
        self.assertNotIn("lessons=", template)
        self.assertNotIn("Pre-review", template)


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
            self.assertIn(f" lessons={arm} forced=yes branch=claude/{key.lower()}-fix\n",
                          (self.state / "arms" / key.lower()).read_text())
            wt = sh("git", "-C", str(self.main), "worktree", "list", "--porcelain").stdout
            path = [l.split(" ", 1)[1] for l in wt.splitlines() if l.endswith(key.lower())][0]
            gitdir = sh("git", "-C", path, "rev-parse", "--absolute-git-dir").stdout.strip()
            self.assertFalse(Path(gitdir, "factory-lessons").exists())  # nothing in the worktree names the arm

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
        self.assertIn(" lessons=on forced=yes branch=claude/eng-4-fix\n", (self.state / "arms" / "eng-4").read_text())

    def test_retry_of_the_same_issue_keeps_both_start_records(self):
        env = dict(self.env, FACTORY_SETUP="false", FACTORY_LESSONS="off")
        sh(str(SCRIPTS / "factory-start"), str(self.main), "ENG-5", "claude", "fix", env=env, check=False)
        sh("git", "-C", str(self.main), "worktree", "remove", "--force", f"{self.main}.wt/eng-5", env=self.env)
        sh("git", "-C", str(self.main), "branch", "-D", "claude/eng-5-fix", env=self.env)
        r = self.start("ENG-5", "on")
        self.assertEqual(r.returncode, 0, r.stderr)
        lines = (self.state / "arms" / "eng-5").read_text().splitlines()
        self.assertEqual([line.split(" ", 1)[1] for line in lines],
                         ["lessons=off forced=yes branch=claude/eng-5-fix", "lessons=on forced=yes branch=claude/eng-5-fix"])

    def test_retry_without_forcing_keeps_the_first_arm(self):
        r = self.start("ENG-6")
        self.assertEqual(r.returncode, 0, r.stderr)
        first = r.stdout.strip().splitlines()[-1]
        for _ in range(4):  # a redraw would differ with probability 1 - 2**-4
            sh("git", "-C", str(self.main), "worktree", "remove", "--force", f"{self.main}.wt/eng-6", env=self.env)
            sh("git", "-C", str(self.main), "branch", "-D", "claude/eng-6-fix", env=self.env)
            r = self.start("ENG-6")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(r.stdout.strip().splitlines()[-1], first)
        lines = (self.state / "arms" / "eng-6").read_text().splitlines()
        self.assertEqual(len(lines), 5)
        self.assertTrue(all(" forced=no " in line for line in lines))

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
