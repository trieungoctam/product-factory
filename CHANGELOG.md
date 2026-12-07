# Changelog

All notable changes are listed here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/)
and versions follow [Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added
- `build`: `references/lessons.md`, nine lessons from confirmed cross-model review findings. With the change's
  `lessons` arm on, the writer runs their checks before the first review and records them in the PR body's
  Pre-review block; the foreman turns a confirmed finding in a new class into a lesson.
- `build`: `factory-start` assigns the `lessons` arm at random and prints `LESSONS=`; `FACTORY_LESSONS=on|off`
  forces it (`off` is the kill switch).
- `build`: `factory-reviews [days]` reports the first-round review PASS rate per arm with a Wilson 95% interval,
  and findings per change, from agent-run's run logs.

- `build`: `factory-reviews` has an experiment section counted by intention to treat (every key first started
  in the window with a random arm, reviewed or not), with the share that reached round 1, first-round PASS and
  the median writer time per arm (`--json --experiment` prints it), plus retries that drew another arm, keys
  left out as forced, round-1 reviews that mention the lessons (a blinding check), and a warning when
  `AGENT_RUN_LOG_DAYS` would delete runs before the readout.
- `build`: `references/lessons-pending.md`, where capture adds lessons while the experiment freezes `lessons.md`.

### Changed
- `build`: the review prompt carries a `Factory: key=… round=…` line and a Sources block with every source
  verbatim, so claims are checked against the source rather than a summary. It never names the change's
  `lessons` arm: `factory-reviews` reads the arm from the start record, and `factory-start` no longer writes
  it into the worktree, so the reviewer is blind to it.
- `build`: `factory-start` records `forced=yes|no` with each start, and a retry of an issue keeps the arm of its
  first start.
- `build`: the PR body gets its Pre-review section only after the round-1 verdict, and the worker, not the
  foreman, runs the lesson checks, so all writer time is in timed `work` runs. A review run that timed out is
  not a verdict; it is rerun once at the same round.

### Fixed
- Codex: every skill's `agents/openai.yaml` `short_description` now fits Codex's 25-64 character limit,
  and `tools/check_skills.py` enforces it.

## [0.1.1] - 2026-12-05

### Fixed
- `build`: `factory-chore` runs `chore_verify` on the untouched target before the writer starts. A check that
  already passes measures nothing, so the run stops, removes its worktree and branch, and names the chore to
  fix, without spending a writer run.
- `build`: the chore reviewer writes in `FACTORY_REVIEW_LANGUAGE` (default English), since its review becomes
  the PR body. Before, a reviewer that loaded the user's global rules could answer in the user's language.

### Changed
- README is now a landing page with a detailed diagram of the whole loop, in light and dark: stations 1–8,
  gates G1–G5, the build hand-off, monitor cases 1–4, decision cases 1–3 and the learning feedback.
  `docs/assets/flow.py` draws it and fails on text that overflows its box.
- The build part of that diagram is drawn as swimlanes: Linear and GitHub, you, the foreman, Droid as coder
  and Codex as reviewer, with every hand-off, the issue state at each step, the rework paths and the real
  `agent-run` commands.
- README section "Why `build` is different": four headline numbers, twelve properties each tied to the script,
  flag or rule that enforces it, and the tools it runs on (`docs/assets/build_highlights.py`).

## [0.1.0] - 2026-12-05

### Added
- Three stages on one production line: `discover` (stations 1–5, gates G1–G2, `discovery.py` for segment
  scans and opportunity scores), `build` (software factory: worktree per issue, draft PR, cross-model review;
  agents never merge) and `experiment` (stations 6–8, gates G3–G5, `expstats.py` for sample size, MDE, SRM,
  sequential monitoring, readout with Holm correction and false positive risk).
- `handoff`: `agent-run` hands work to any installed coding agent (Droid, Claude Code, Codex, pi, omp,
  Gemini, Cursor, OpenCode, Antigravity, Kimi, Amp, or one added in config), with health checks,
  fallback, a sandbox gate for agents that run shell unsandboxed, and reviewer choice by model family.
- `linear`: bets as Linear projects, station files as project documents, gates and monitoring looks as
  project updates with health; `linear.py` (standard library, no delete command) for harnesses without the
  Linear MCP; a no-code setup guide.
- `build`: `factory-pickup` picks the next Ready Linear issue on a schedule behind a kill switch, a WIP
  limit and a green default branch; PR bodies say `Fixes <KEY>` so Linear moves statuses on its own.
- Claude Code plugin and marketplace manifests; Codex installs the same plugin.
- `install.sh` links the skills for every installed harness (Claude Code, Codex, Droid, pi, omp,
  Gemini, Cursor, OpenCode, Amp, Antigravity, Kimi), or for one project.
- Routing evals (`tools/trigger_eval.py`: recall, false triggers and precision with Wilson intervals) and
  skill lint (`tools/check_skills.py`).
- `build`: `factory-chore` (chore lane with a small bash contract, cross-model review, draft PR, optional Linear
  issue), `factory-tick` (hourly sync, opt-in pickup) and `factory-stats` (PRs per agent, hours to merge, rework).
- Shared lane gates: kill switch, review queue, drafts in flight, Codex usage window; usage limits are skips.
- `FACTORY_REPO=owner/repo` for remotes behind an SSH host alias.
- CI on Linux (Python 3.12, 3.13) and macOS system Python, with shellcheck.

[Unreleased]: https://github.com/trieungoctam/product-factory/compare/v0.1.1...HEAD
[0.1.1]: https://github.com/trieungoctam/product-factory/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/trieungoctam/product-factory/releases/tag/v0.1.0
