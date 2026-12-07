---
name: build
description: Software-factory playbook for tracker issues worked by any installed coding agent (Factory Droid, Claude Code, Codex, pi and more) - foreman (plan, start a worker in its own git worktree, check its work, ship a draft PR, cross-model review, hand the PR to the human) and worker (implement one issue and prove it; the foreman commits and opens the PR). Use when asked to run, plan, dispatch, review or take over an issue (ENG-123, #42) with agents, to build the issue skill discover handed over, or when a prompt says you are a factory worker. Not for one-off questions to another model, and never for merging.
---

# Build

The issue tracker is the control panel. One issue, one worktree, one branch, one PR, one writing agent.
The writer is never the reviewer. The human approves plans for size M/L and **merges**; agents never merge.

## Issue states

| State | Meaning | Moved by |
|---|---|---|
| Backlog | Not enough information | human |
| Todo | Has Acceptance + Validation; waiting for a plan | human |
| Ready | Plan approved (S: foreman approves; M/L: human approves) | foreman (S) / human (M/L) |
| In Progress | Worker is working in a worktree | foreman |
| Review | Draft PR open; cross-review and Validation rerun | foreman |
| In Review | Evidence complete; waiting for the human to review and merge | foreman |
| Done | PR merged | human / tracker integration |

Map these to your tracker's states once and write the mapping in the repo's `AGENTS.md`.
Rework: the human moves the issue back to **Todo** with a comment "Rework: …". The foreman writes a new plan
on a new branch from the default branch.

## Limits
- At most 3 issues in In Progress + Review at once. In Review reaches 5: stop dispatching, tell the human.
- Cross-review at most 2 rounds; CI fixes at most 2 rounds. Beyond that, move to In Review with a note; the
  human decides.
- Agent usage quota near its limit: stop dispatching, tell the human.

## Scripts
`scripts/` holds the deterministic steps so the model never improvises git. They need `git`, `gh`, `jq`.
Below, `$F` is this skill's `scripts/` directory.

| Script | Does |
|---|---|
| `factory-start <repo> <KEY> <agent> <slug>` | fetch, worktree `<repo>.wt/<key>` on branch `<agent>/<key>-<slug>` from the default branch, run worktree setup, assign the `lessons` arm |
| `factory-ship <wt> "<title>" <pr-body.md>` | commit all, block `.env` and tool output, push, open or update a draft PR |
| `factory-sync <repo>` | default-branch health, update agent PRs that are behind, check summary; exit 1 when red |
| `factory-done <wt>` | after merge/close: remove worktree and local branch (refuses if PR open or changes left) |
| `factory-pickup <repo> --team KEY` | for a schedule: pick the next Ready Linear issue for this repo behind the lane gates; starts `FACTORY_FOREMAN` only if set |
| `factory-tick <repo> [pickup options]` | the hourly job: `factory-sync` always, `factory-pickup` only when `pickup.enabled` exists |
| `factory-chore <repo> <chore>` | chore lane: one machine-verified change per run (a `chores/<name>.sh` contract), reviewed by another model family, shipped as a PR |
| `factory-stats <repo> [days]` | factory numbers from GitHub: PRs per agent, hours to merge, rework, queue sizes |
| `factory-reviews [days]` | first-round cross-model review PASS rate per `lessons` arm (Wilson 95% CI), findings per change, from agent-run's logs |
| `agent-run <agent\|auto> <read\|edit\|work> <dir>` | run any installed agent CLI headless (from skill `handoff`) |

## With Linear (skill `linear`)
When the tracker is Linear, read and write it through skill `linear` (Linear MCP, else `linear.py`):
- Read the issue: `issue get <KEY>`; it must hold Acceptance, Validation and `Repo: owner/repo`.
- Workpad: `comment upsert <KEY> --marker "## Agent Workpad" --body-file workpad.md`, never a second comment.
- Moves Linear cannot see: Todo → Ready after plan approval (S only), Ready → In Progress at dispatch, plus the
  label `agent/<writer>`. Leave PR-driven moves (In Review, Done) to Linear's GitHub integration: the branch
  from `factory-start` holds the key and the PR body says `Fixes <KEY>`.
- After shipping: `link <KEY> --url <pr-url> --title "PR #<n>"`.
- Scheduled pickup: `factory-pickup <repo> --team <KEY>` (dry run unless `FACTORY_FOREMAN` is set). Turn it on
  only after a few weeks of manual runs go well; `pickup.disabled` in the state folder stops it.

## Scheduled lanes
`factory-tick`, `factory-pickup` and `factory-chore` run unattended and share the same gates, so they never pile
work on people: a kill switch (`<lane>.disabled` in `$FACTORY_STATE_DIR`, default
`~/.local/state/product-factory`), at most `FACTORY_MAX_REVIEW` (5) agent PRs waiting for a person, at most
`FACTORY_MAX_INFLIGHT` (3) drafts in flight, and the Codex usage window below `FACTORY_MAX_QUOTA` (90%). A run
that hits an agent's usage limit is a skip, not a failure. Each run writes a report next to the switches.
A chore lives in `$FACTORY_CHORES_DIR`, `<repo>/.factory/chores/` or this skill's `chores/`; see
`chores/no-explicit-any.sh` for the contract. Turn pickup on only after `factory-stats` holds for a couple of
weeks.

## Agents are dynamic
Any coding-agent CLI on the machine can write or review. `$F/agent-run --list` shows installed agents,
their safe modes and health; `$F/agent-run --doctor` checks them live. Choose per issue:
- **Writer**: the agent the issue names (label or comment), else `auto` = first healthy agent with a
  `work` mode, in `AGENT_RUN_ORDER`. The branch prefix is the writer's name. By default only agents that
  run shell inside a sandbox or guard (codex: OS sandbox; claude: auto-mode classifier) can be writers.
  Agents that run shell with full user rights (droid, pi, omp, gemini, … see `--list`) need
  `AGENT_RUN_ALLOW_UNSANDBOXED=<agent>`, set by the human for that machine; use them only on a machine or
  container without production credentials.
- **Reviewer**: always a different model: `auto read --writer <writer>[:<model>]`, read-only. It skips
  every agent on the writer's model family (two CLIs on the same model are not a cross-model review).
- Parallel issues may use different writers to spread quota.
`FACTORY_AGENTS` (default: every agent `agent-run` knows) lists the branch prefixes the scripts treat as
agent work. New agents go in `~/.config/agent-run/agents.json`.

## Foreman

1. **Take work.** Only issues in Todo/Ready with Acceptance and Validation (`templates/issue.md`).
   Missing: comment a question and leave the state alone.
2. **Plan.** Read the repo's `AGENTS.md`/`CLAUDE.md` and the related code. Create or update **exactly one**
   comment `## Agent Workpad` (`templates/workpad.md`): files to change, steps, risks, how to verify.
   Size S: move to Ready. Size M/L: keep in Todo and ask the human to approve the plan.
3. **Dispatch (Ready).** Never work in the main checkout; the human may have work in progress there.
   ```bash
   writer=$($F/agent-run --pick work)              # or the agent the issue asks for
   $F/factory-start <repo> ENG-123 "$writer" <slug> # prints WORKTREE=, BRANCH= and LESSONS=
   ```
   Move to In Progress. Write the prompt from `templates/worker-prompt.md` (issue, plan, Acceptance,
   Validation, write scope, and with `LESSONS=on` the Pre-review step below) and run the worker headless, in
   the background:
   ```bash
   $F/agent-run <writer> work <wt> --effort medium < prompt.md
   ```
   It prints the report, `AGENT:` and `LOG:`; record them in the workpad. `auto` falls back to the next
   healthy agent only when a failed run left the worktree unchanged. Run issues in parallel only when their write scopes do not overlap.
4. **Check the worker.** Do not trust its report: read `git -C <wt> status` and `git -C <wt> diff`, rerun
   every Validation command. Gaps go back to the worker (one round each). **Pre-review**: the arm is
   `LESSONS=` (also in `$FACTORY_STATE_DIR/arms/<key>`). With `on`, the worker runs the checks of this skill's
   `references/lessons.md` (absolute path in the worker prompt) inside its timed `work` run and reports one
   line per lesson (`L<n> done: <evidence>` or `L<n> n/a: <why>`) and the minutes. Verify them; a missing or
   wrong check goes back to the worker, never done by you, so all writer time is in the `work` runs. With
   `off`, skip it: that is the control arm, so do not use the lessons there either. When it passes, write the
   PR body from `templates/pr.md` to a file outside the repo, **without** the Pre-review section (keep it in
   the workpad), then:
   ```bash
   $F/factory-ship <wt> "<type>(<scope>): <summary> (ENG-123)" <pr-body.md>
   ```
   Repo hooks (tests, commitlint) run at commit; red goes back to the worker.
5. **Cross-review** (move to Review). A different agent reviews, read-only:
   `$F/agent-run auto read <wt> --effort high --writer <writer> < review.md`, prompt from
   `templates/review-prompt.md`. The reviewer gets the issue and the diff, never the writer's self-assessment.
   Both arms: the prompt starts with the `Factory: key=… round=…` line that `factory-reviews` counts, and
   its Sources block holds every source **verbatim**, never a summary. The reviewer is blind to the arm: the
   prompt never names the arm, the lessons, the Pre-review block or the PR body, and points only to the issue,
   the Sources and the diff (`factory-reviews` reads the arm from the start record, and lists round-1 reviews
   that mention the lessons or the Pre-review, as a blinding check). Nothing that names the arm is published
   before the round-1 verdict: after it, add the Pre-review section to the PR body (`factory-ship` again).
   A review run that timed out or gave no PASS/BLOCK verdict is rerun once at the same round.
   `BLOCK` → back to the worker (max 2 rounds). `PASS` → step 6.
   **Capture**: check each BLOCK finding. Confirmed, in a class no lesson covers: add or merge a one-line
   lesson in this skill's `references/lessons.md` (12 at most), with the finding as its source. While the
   lessons experiment runs, `lessons.md` is frozen: add it to `references/lessons-pending.md` instead. When the
   change is in this pack's repo and the file is in its write scope, in this PR; otherwise in a separate PR to
   the pack, linked to the finding. Write `Lessons added: L<n> from <finding>` in that PR's body.
   A false positive (the source backs the claim) is a prompt fix, never a lesson: the same route (this PR
   when the template is in scope, else a linked PR to the pack), with `Prompt fix: <what> from <finding>`.
6. **Hand to the human.** Wait for CI (`gh pr checks <n> --watch`). Red because of the PR: back to the
   worker. Red before the PR: prove it (same failure on the default branch), open a separate issue, note it
   in the PR. With full Proof of work: `gh pr ready <n>`, move to In Review, update the workpad, comment a
   3-line summary.
7. **Merge (human) and after.** Without "require branches to be up to date", two green PRs can still break
   the default branch together. Merge **one PR at a time**; after each merge run `$F/factory-sync <repo>`
   and merge the next only when it is green on the new base. Default branch red: stop dispatching, open a
   fix issue with top priority. Clean up with `$F/factory-done <wt>`.
8. **Learn from failures.** The same worker mistake twice: propose a harness fix (lint, test, `AGENTS.md`,
   this skill, a lesson), not only a better prompt. `$F/factory-reviews 14` shows first-round PASS per arm.
   Where the experiment's events come from: change started = `$FACTORY_STATE_DIR/arms/<key>` (start time,
   arm, `forced=yes|no` and branch, one line per start, written by `factory-start` and kept after the
   worktree is gone; a retry keeps the first arm), then the PR body's `Lessons:` line and the review's
   `Factory:` marker (round 1); review verdict = agent-run's run logs;
   pre-review done = the Pre-review block; lesson added = a `Lessons added: L<n> from <finding>` line in the
   PR body of the change that captured it. Count from the experiment's launch:
   `$F/factory-reviews --since <date>`; its experiment section counts by intention to treat (every key first
   started in the window with a random arm, reviewed or not) and gives writer time per arm. The launch date is
   the local-time day (agent-run names runs in local time) after the last PR of the lessons build merges
   (DYN-146), so the build's own changes, started with a forced arm, are not counted; at launch, check that no
   build review falls on or after it.
   agent-run deletes run logs after `AGENT_RUN_LOG_DAYS` (default 14), so at launch set it to 120 or more in
   the environment of every shell that runs agent-run, for as long as the experiment lasts; `factory-reviews`
   warns when its own value is lower.

## Worker

You get one issue in its own worktree. The prompt has Acceptance, Validation and a write scope.
1. Read `AGENTS.md`/`CLAUDE.md`. Edit only inside the write scope; needing more means stop and report it.
2. Reproduce the problem or record current behaviour before changing anything; note command and result.
3. Follow the plan. Note every deviation and why.
4. Run **every** Validation command; fix until green. Never delete or loosen a test to get green.
   With `lessons=on` in the prompt, also run the checks of the lessons file it names that apply, and write
   the `L<n> done: <evidence>` / `L<n> n/a: <why>` lines and the minutes in the report's Pre-review section.
5. **Do not commit, push or open a PR.** Leave changes uncommitted; the foreman ships them.
6. The final message is the report, with exactly these sections: Result, Files changed, Validation
   (command → short result), Pre-review (only with `lessons=on`), Proposed commit title (Conventional
   Commits with the issue key), Deviations from plan, Out of scope (for the foreman to file), Uncertain.
Never merge, push to the default branch, force push, use `--no-verify`, or spawn sub-agents.
Dependency bumps: edit the version specifier and refresh only the lockfile entry; avoid commands that
re-resolve every transitive dependency.

## A repo is factory-ready when
1. `AGENTS.md` (or `CLAUDE.md`) is short and works as an index; it maps tracker states and names the commands.
2. One command checks everything in under about 5 minutes.
3. Agents cannot push to the default branch (GitHub ruleset, or a repo git hook where rulesets are unavailable).
4. CI runs on PRs. `.env.example` exists; agents never need production secrets.
5. A worktree runs on its own: `scripts/setup-worktree`, a `setup:worktree` package script, or
   `FACTORY_SETUP="<cmd>"` installs deps, builds and reinstalls git hooks.
6. With an `upstream` remote, run `gh repo set-default <owner/repo>` once; the scripts always pass `-R`
   for `origin`.
