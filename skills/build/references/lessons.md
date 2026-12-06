# Lessons: what cross-model review keeps catching

Read this before sending a change to review when the change's `lessons` arm is `on` (see SKILL.md, Foreman
step 4). Walk the lessons whose **Applies to** matches the change, run each **Check**, and write the result in
the PR body's **Pre-review** block: `L<n> done: <evidence>` or `L<n> n/a`.

Each lesson came from findings that a reviewer of another model family confirmed. The ids in **From** point to
the seed data in the DYN Teach ticket (Linear project P-DYN-8, document 03 Segments). The file stays at 12
lessons or fewer: a new lesson merges with an old one or replaces it. False positives never become lessons:
they are fixed in the review prompt (Sources block).

## Claims and sources

**L1. Every public claim maps to a line of the source.**
Applies to: anything a person will read as fact: README, profile, docs, alt text, diagrams, code comments
and docstrings, and the PR description's account of what the change does. Quote or closely follow the source; do not merge two facts into a stronger one, upgrade a role,
or describe a design idea as a shipped product. Names, roles and numbers stay verbatim.
Check: list each claim with the source line it comes from (`claim → source`) in the Pre-review block.
From: 4, 5, 6, 7, 12, 14, 19, 21, 31.

**L2. The reviewer gets the sources verbatim.**
Applies to: every review. Paste the source text (owner's words, issue, spec) into the review prompt's
Sources block; never a summary. A reviewer that cannot see the source will flag true claims.
Check: the review prompt has a non-empty Sources block.
From: false positives 2, 3, 16, 17 (prompt fix, not a writer defect).

## Display

**L3. Render every variant and look at each.**
Applies to: images, SVG, HTML, anything with light/dark, mobile or animated variants.
Check: render each variant to PNG (for example `rsvg-convert -w <width> in.svg -o out.png`, or a headless
browser screenshot) and open every file. Name the files in the Pre-review block.
From: 25 (a missing label only visible in the render).

**L4. Variants show the same content.**
Applies to: anything with more than one variant (light/dark, desktop/mobile, animated/static).
Check: list the text and links in each variant and compare; a variant may be shorter, never different.
From: 22, 23.

**L5. Contrast is measured, not judged.**
Applies to: text and meaningful marks on a background.
Check: compute WCAG contrast for each text/background pair (text ≥ 4.5:1, large text and non-text marks such
as chart levels ≥ 3:1 against their neighbours), and write the lowest value per variant.
From: 8, 11, 32.

**L6. Text fits at the real display size.**
Applies to: images that a page scales down (a GitHub README column is about 830 px wide; a phone about
360 px), labels near other elements.
Check: render at the display width; text stays ≥ about 12 px after scaling, nothing touches or overflows its
box (measure the widest string against its box).
From: 18, 20, 30, 33.

## Motion

**L7. The finished state is the default; motion only adds to it.**
Applies to: CSS/SVG animation.
Check: render with animation off (a static renderer such as `rsvg-convert`) and the picture is complete;
`prefers-reduced-motion: reduce` stops every moving part.
From: 9, 10, 15 (first seen; not yet repeated).

## Code and workflows

**L8. Run on the oldest supported interpreter and on empty input.**
Applies to: scripts.
Check: parse or run with the oldest version the project supports (for example
`uv run --python 3.9 python -c "import ast,sys; ast.parse(open(sys.argv[1]).read())" file.py`), and test the
empty and edge inputs (no data, zero, one item).
From: 24, 27.

**L9. Workflows act only where they should, as the documented identity.**
Applies to: CI and scheduled workflows that write (commit, push, comment).
Check: the job is guarded to the intended branch or event, pushes to an explicit ref, and uses the bot
identity the platform documents; compare each against the official docs and cite them.
From: 26, 28.

## Links and data

**L10. Every link and external image answers; data comes from where production reads it.**
Applies to: URLs, badges, remote images, generated data.
Check: `curl -sI -o /dev/null -w '%{http_code}' <url>` is 200 for each; generated data is produced by the same
job and token that production uses, not by a local re-fetch.
From: 1, 13, 29.
