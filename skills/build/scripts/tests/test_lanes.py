"""factory-chore, factory-tick and factory-stats end to end: local bare origin, fake gh, fake agents.
No network, no real agent CLI (PATH holds only fakes and system tools). Run: python3 -m unittest discover -s scripts/tests"""
import json
import os
import shutil
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent

FAKE_GH = r'''#!/usr/bin/env python3
import json, os, sys
path = os.environ["FAKE_GH_STATE"]
st = json.load(open(path)) if os.path.exists(path) else {"calls": [], "prs": [], "all": []}
a = sys.argv[1:]
st["calls"].append(a)
out, code = "", 0
def save(): json.dump(st, open(path, "w"))
if a[:2] == ["repo", "view"]:
    out = "main"
elif a[:2] == ["run", "list"]:
    out = "[]"
elif a[:2] == ["pr", "list"]:
    out = json.dumps(st["all"] if "all" in a[a.index("--state") + 1:a.index("--state") + 2] else
                     [p for p in st["prs"] if p["state"] == "OPEN"])
elif a[:2] == ["pr", "view"]:
    m = [p for p in st["prs"] if p["headRefName"] == a[2] and p["state"] == "OPEN"]
    out, code = (m[0]["url"], 0) if m else ("", 1)
elif a[:2] == ["pr", "create"]:
    head = a[a.index("--head") + 1]
    url = f"https://github.com/acme/app/pull/{len(st['prs']) + 1}"
    st["prs"].append({"headRefName": head, "isDraft": "--draft" in a, "state": "OPEN", "url": url})
    out = url
elif a[:2] == ["pr", "checks"]:
    code = int(os.environ.get("FAKE_CHECKS_RC", "0"))
elif a[:2] == ["pr", "ready"]:
    for p in st["prs"]:
        if p["url"] == a[2]: p["isDraft"] = False
save()
if out: print(out)
sys.exit(code)
'''

WORKER = r'''#!/usr/bin/env python3
import sys, pathlib
sys.stdin.read()
wt = pathlib.Path(sys.argv[1])
f = wt / "notes.txt"
f.write_text(f.read_text().replace("TODO", "DONE"))
print("Result: replaced TODO")
'''

REVIEWER = r'''#!/usr/bin/env python3
import os, sys
prompt = sys.stdin.read()
if os.environ.get("FAKE_PROMPT_LOG"):
    open(os.environ["FAKE_PROMPT_LOG"], "w").write(prompt)
print(os.environ.get("FAKE_VERDICT", "PASS"))
print("notes.txt:1 — fine")
'''

CHORE = r'''CHORE_SLUG=todo
chore_target() { grep -q TODO "$1/notes.txt" 2>/dev/null && echo "notes.txt 1"; }
chore_prompt() { echo "Replace TODO with DONE in $2 (worktree $1, key $4)"; }
chore_verify() { ! grep -q TODO "$1/$2" && echo "no TODO left in $2"; }
chore_title() { echo "chore(notes): finish $1"; }
'''


def exe(path, body):
    path.write_text(body)
    path.chmod(path.stat().st_mode | stat.S_IEXEC)


def git(*args, cwd=None, env=None):
    return subprocess.run(["git", *args], cwd=cwd, env=env, check=True, capture_output=True, text=True)


class Lanes(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = Path(self.tmp.name)
        self.bin = t / "bin"
        self.bin.mkdir()
        exe(self.bin / "gh", FAKE_GH)
        for tool in ("jq", "git", "perl"):
            found = shutil.which(tool)
            if found:
                (self.bin / tool).symlink_to(found)
        fakes = t / "fakes"
        fakes.mkdir()
        exe(fakes / "worker", WORKER)
        exe(fakes / "reviewer", REVIEWER)
        cfg = t / "cfg" / "agent-run"
        cfg.mkdir(parents=True)
        (cfg / "agents.json").write_text(json.dumps({
            "codex": {"bin": str(fakes / "worker"), "prompt": "stdin", "base": [str(fakes / "worker"), "{dir}"],
                      "modes": {"read": [], "edit": [], "work": []}, "tail": [], "family": "openai",
                      "unsandboxed": [], "login": []},
            "claude": {"bin": str(fakes / "reviewer"), "prompt": "stdin", "base": [str(fakes / "reviewer")],
                       "modes": {"read": [], "edit": [], "work": []}, "tail": [], "family": "anthropic",
                       "unsandboxed": [], "login": []}}))
        self.state = t / "state"
        self.gh_state = t / "gh.json"
        self.env = {"PATH": f"{self.bin}:/usr/bin:/bin", "HOME": str(t / "home"), "TMPDIR": str(t),
                    "FAKE_GH_STATE": str(self.gh_state), "FACTORY_STATE_DIR": str(self.state),
                    "FACTORY_REPO": "acme/app", "XDG_CONFIG_HOME": str(t / "cfg"),
                    "AGENT_RUN_HEALTH": str(t / "health.json"), "AGENT_RUN_LOGS": str(t / "runs"),
                    "AGENT_RUN_ORDER": "claude,codex", "CODEX_HOME": str(t / "codex"),
                    "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
                    "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com"}
        (t / "home").mkdir()
        self.main = t / "app"
        self.main.mkdir()
        git("init", "-q", "-b", "main", cwd=self.main, env=self.env)
        git("config", "core.excludesFile", os.devnull, cwd=self.main)
        (self.main / "notes.txt").write_text("TODO: finish\n")
        (self.main / ".factory" / "chores").mkdir(parents=True)
        (self.main / ".factory" / "chores" / "todo.sh").write_text(CHORE)
        git("add", "-A", cwd=self.main, env=self.env)
        git("commit", "-q", "-m", "init", cwd=self.main, env=self.env)
        bare = t / "origin.git"
        git("clone", "-q", "--bare", str(self.main), str(bare), env=self.env)
        git("remote", "add", "origin", str(bare), cwd=self.main)
        git("fetch", "-q", "origin", cwd=self.main, env=self.env)

    def tearDown(self):
        self.tmp.cleanup()

    def run_script(self, *args, extra=None):
        return subprocess.run([str(SCRIPTS / args[0]), *args[1:]], env={**self.env, **(extra or {})},
                              capture_output=True, text=True, timeout=120)

    def gh(self):
        return json.loads(self.gh_state.read_text()) if self.gh_state.exists() else {"calls": [], "prs": []}

    def seed_prs(self, prs, all_prs=None):
        self.gh_state.write_text(json.dumps({"calls": [], "prs": prs, "all": all_prs or []}))

    # ---------------------------------------------------------------- chore lane

    def test_chore_ships_reviewed_pr_and_marks_ready(self):
        r = self.run_script("factory-chore", str(self.main), "todo")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("Verify: PASS", r.stdout)
        self.assertIn("Review: PASS", r.stdout)
        self.assertIn("ready for a person", r.stdout)
        prs = self.gh()["prs"]
        self.assertEqual(len(prs), 1)
        self.assertTrue(prs[0]["headRefName"].startswith("codex/chore-todo-"))
        self.assertFalse(prs[0]["isDraft"])
        self.assertTrue(any("FAMILY: anthropic" in line for line in r.stdout.splitlines()),
                        "the reviewer must come from a different model family than the writer")
        arms = list((self.state / "arms").iterdir())
        self.assertEqual([f.read_text().splitlines()[0] for f in arms], ["lessons=off"],
                         "chores stay outside the lessons experiment")

    def review_prompt(self, extra=None):
        log = Path(self.tmp.name) / "review-prompt.txt"
        r = self.run_script("factory-chore", str(self.main), "todo", extra={"FAKE_PROMPT_LOG": str(log), **(extra or {})})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return log.read_text()

    def test_chore_review_is_written_in_english_by_default(self):
        self.assertIn("write it in English", self.review_prompt())

    def test_chore_review_language_can_be_set(self):
        self.assertIn("write it in German", self.review_prompt({"FACTORY_REVIEW_LANGUAGE": "German"}))

    def test_chore_stops_when_verify_passes_before_any_change(self):
        chore = self.main / ".factory" / "chores" / "todo.sh"
        chore.write_text(CHORE.replace('! grep -q TODO "$1/$2" && echo', 'echo'))
        git("commit", "-qam", "broken check", cwd=self.main, env=self.env)
        git("push", "-q", "origin", "HEAD:main", cwd=self.main, env=self.env)
        r = self.run_script("factory-chore", str(self.main), "todo")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("the check is broken", r.stdout)
        self.assertNotIn("## Worker", r.stdout)
        self.assertEqual(self.gh()["prs"], [])
        self.assertEqual(git("worktree", "list", cwd=self.main).stdout.count("\n"), 1)
        self.assertNotIn("chore-todo", git("branch", "--list", cwd=self.main).stdout)

    def test_chore_block_keeps_draft(self):
        r = self.run_script("factory-chore", str(self.main), "todo", extra={"FAKE_VERDICT": "BLOCK"})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("Kept as draft", r.stdout)
        self.assertTrue(self.gh()["prs"][0]["isDraft"])

    def test_chore_nothing_to_do_cleans_up(self):
        (self.main / "notes.txt").write_text("all good\n")
        git("commit", "-qam", "clean", cwd=self.main, env=self.env)
        git("push", "-q", "origin", "HEAD:main", cwd=self.main, env=self.env)
        r = self.run_script("factory-chore", str(self.main), "todo")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("nothing left to do", r.stdout)
        self.assertEqual(git("worktree", "list", cwd=self.main).stdout.count("\n"), 1)
        self.assertNotIn("chore-todo", git("branch", "--list", cwd=self.main).stdout)

    def test_chore_kill_switch_and_queue_limits(self):
        self.state.mkdir(parents=True)
        (self.state / "chore.disabled").touch()
        r = self.run_script("factory-chore", str(self.main), "todo")
        self.assertIn("switched off", r.stdout)
        (self.state / "chore.disabled").unlink()
        ready = [{"headRefName": f"claude/eng-{i}-x", "isDraft": False, "state": "OPEN", "url": f"u{i}"} for i in range(5)]
        self.seed_prs(ready)
        r = self.run_script("factory-chore", str(self.main), "todo")
        self.assertIn("review queue full", r.stdout)
        drafts = [{"headRefName": f"codex/eng-{i}-x", "isDraft": True, "state": "OPEN", "url": f"d{i}"} for i in range(3)]
        self.seed_prs(drafts)
        r = self.run_script("factory-chore", str(self.main), "todo")
        self.assertIn("already in flight", r.stdout)
        self.assertNotIn(["pr", "create"], [c[:2] for c in self.gh()["calls"]])

    def test_chore_skips_when_codex_quota_high(self):
        sessions = Path(self.env["CODEX_HOME"]) / "sessions" / "2026"
        sessions.mkdir(parents=True)
        (sessions / "rollout-1.jsonl").write_text(json.dumps(
            {"payload": {"type": "token_count", "rate_limits": {"primary": {"used_percent": 93.0}}}}) + "\n")
        r = self.run_script("factory-chore", str(self.main), "todo")
        self.assertIn("Codex usage at 93", r.stdout)

    def test_chore_unknown_name(self):
        r = self.run_script("factory-chore", str(self.main), "nope")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("no chore 'nope'", r.stderr)

    # ---------------------------------------------------------------- tick and stats

    def test_tick_syncs_and_runs_pickup_only_when_enabled(self):
        r = self.run_script("factory-tick", str(self.main))
        self.assertEqual(r.returncode, 0)
        log = next((self.state / "tick").glob("*.log")).read_text()
        self.assertIn("sync rc=0", log)
        self.assertNotIn("pickup rc=", log)
        (self.state / "pickup.enabled").touch()
        self.run_script("factory-tick", str(self.main))  # no --team: pickup refuses, tick still exits 0
        log = next((self.state / "tick").glob("*.log")).read_text()
        self.assertIn("pickup rc=2", log)

    def test_stats_counts_agent_prs_only(self):
        all_prs = [
            {"number": 1, "headRefName": "codex/eng-1-a", "state": "MERGED", "isDraft": False, "title": "a",
             "createdAt": "2099-01-01T00:00:00Z", "mergedAt": "2099-01-01T10:00:00Z"},
            {"number": 2, "headRefName": "codex/eng-2-b", "state": "CLOSED", "isDraft": False, "title": "b",
             "createdAt": "2099-01-02T00:00:00Z", "mergedAt": None},
            {"number": 3, "headRefName": "claude/eng-3-c", "state": "OPEN", "isDraft": False, "title": "c",
             "createdAt": "2099-01-03T00:00:00Z", "mergedAt": None},
            {"number": 4, "headRefName": "feature/human", "state": "MERGED", "isDraft": False, "title": "d",
             "createdAt": "2099-01-03T00:00:00Z", "mergedAt": "2099-01-03T01:00:00Z"}]
        self.seed_prs([], all_prs)
        r = self.run_script("factory-stats", str(self.main), "7")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("| codex | 2 | 1 | 1 | 0 |", r.stdout)
        self.assertIn("| claude | 1 | 0 | 0 | 1 |", r.stdout)
        self.assertNotIn("feature", r.stdout)
        self.assertIn("Hours to merge (median): 10", r.stdout)
        self.assertIn("Rework (proxy: closed without merge): 50%", r.stdout)


if __name__ == "__main__":
    unittest.main()
