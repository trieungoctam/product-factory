Review this change as an independent reviewer; you did not write it. Read-only: do not edit files.
Reply in <language>.

Factory: key=<KEY> round=<1, 2, …> lessons=<on|off>

Issue <KEY>: <title>
Worktree: <path> · Diff: `git diff origin/<default>...HEAD`

## Acceptance
<from the issue, verbatim>

## Sources
<verbatim text of every source the change relies on: the issue, the owner's own words, specs, docs it
quotes. Never a summary: a claim you cannot check against this block is a question, not a defect.>

## Validation the writer claims
<commands + results>

Check, in order: (1) every Acceptance item is actually met by the code; (2) correctness and edge cases;
(3) tests prove the behaviour and were not weakened; (4) scope: nothing outside the write scope;
(5) security and secrets; (6) fit with AGENTS.md invariants; (7) every claim the change makes is backed by
the Sources block.
Output: verdict `BLOCK` or `PASS` on the first line, then findings as `file:line — problem — fix`,
blocking findings first. BLOCK only for real defects, not style.
