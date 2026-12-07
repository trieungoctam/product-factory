"""factory-reviews (implementation of the factory-reviews wrapper)

factory-reviews [days=7] [--since YYYY-MM-DD] [--runs DIR] [--json]

First-round cross-model review PASS rate, per `lessons` arm, from agent-run's run logs (standard library only).

A review run is an agent-run `read` run whose answer starts with PASS or BLOCK, after any headings, blank
lines or bold. The answer is last.md, or stdout.txt for agents other than Codex (as agent-run reads it).
Runs are grouped into changes, in time order:
- with the marker line the review prompt carries (templates/review-prompt.md),
  `Factory: key=<KEY> round=<n> lessons=<on|off>`: a round 1 starts a new change for that key (a reworked
  issue is a new change), a later round joins the key's latest change. A change whose round 1 is not in the
  window or not on disk is counted as incomplete and left out of the rate, never as a first-round result.
- without a marker (runs from before the marker existed): by the run's directory name plus the first sentence
  of the prompt's "Change" paragraph. Arm: `unknown`.
The arm of a change is the arm of its round 1. A change passes on the first round when its round-1 review
says PASS. Findings are the list items and `file:line — problem — fix` lines of BLOCK answers; their class is
a rough keyword guess, for spotting a class that keeps coming back.

Runs live in $AGENT_RUN_LOGS, else $XDG_STATE_HOME/agent-run/runs (default ~/.local/state/agent-run/runs).
"""
import argparse
import json
import math
import os
import re
import sys
from datetime import datetime, timedelta
from pathlib import Path

RUN_DIR = re.compile(r"^(\d{8}-\d{6})-\d+-(.+?)-(read|edit|work)-(.+)$")
MARKER = re.compile(r"^Factory:\s*key=(\S+)\s+round=(\d+)\s+lessons=(on|off)\b", re.M)
VERDICT = re.compile(r"^\W*(PASS|BLOCK)\b")
# A list item, or an unbulleted `path:line — problem — fix` line: the path has a letter in any script
# (Dockerfile:7 and 中文.脚本:7 count, a time such as 12:30 does not) and the line has two dash separators
# (em or en dash; a hyphen is arithmetic or a range, not a separator).
ITEM = re.compile(r"^\s*(?:(?:[-*]|\d+[.)])\s+\S"
                  r"|`?[^\s:`]*[^\W\d_][^\s:`]*:\d+(?:-\d+)?`?\s+[\u2014\u2013]\s.*\S\s+[\u2014\u2013]\s+\S)")
CLASSES = [  # first match wins; order matters (a contrast finding often mentions "text")
    ("motion", r"animat|motion|keyframe|typing effect"),
    ("display", r"contrast|overflow|too small|tiny|truncat|render|legend|label|mobile|dark|light mode|layout|"
                r"touches|font|px\b"),
    ("links-data", r"\burl\b|link|404|503|\b200\b|fetch|drift|badge|image src"),
    ("claims", r"claim|source|says|states|wording|describ|misrepresent|implies|overstat|alt text"),
    ("code", r"python|test|workflow|branch|exception|error|fails|edge case|empty|syntax|bot|ci\b|push"),
]


def runs_root(arg):
    if arg:
        return Path(arg)
    if os.environ.get("AGENT_RUN_LOGS"):
        return Path(os.environ["AGENT_RUN_LOGS"])
    state = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state"))
    return state / "agent-run" / "runs"


def read_answer(d, agent):
    for name in ("last.md",) if agent == "codex" else ("last.md", "stdout.txt"):
        f = d / name
        if f.is_file() and f.stat().st_size > 0:
            return f.read_text(encoding="utf-8", errors="replace")
    return ""


def verdict(text):
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        m = VERDICT.match(line)
        return m.group(1) if m else None
    return None


def findings(text):
    return [line.strip() for line in text.splitlines() if ITEM.match(line)]


def classify(item):
    low = item.lower()
    for name, pattern in CLASSES:
        if re.search(pattern, low):
            return name
    return "other"


def legacy_change(prompt):
    """First sentence of the paragraph that starts with 'Change', else of the prompt's second paragraph."""
    paras = [p.strip() for p in re.split(r"\n\s*\n", prompt) if p.strip()]
    para = next((p for p in paras if p.lower().startswith("change")), paras[1] if len(paras) > 1 else "")
    return re.split(r"(?<=[.])\s", " ".join(para.split()), maxsplit=1)[0][:160]


def load(root, since):
    reviews = []
    for d in sorted(root.iterdir()) if root.is_dir() else []:
        m = RUN_DIR.match(d.name)
        if not m or m.group(3) != "read":
            continue
        when = datetime.strptime(m.group(1), "%Y%m%d-%H%M%S")
        if when < since:
            continue
        answer = read_answer(d, m.group(2))
        v = verdict(answer)
        if not v:
            continue  # not a review (a question, or no answer)
        prompt_file = d / "prompt.md"
        prompt = prompt_file.read_text(encoding="utf-8", errors="replace") if prompt_file.is_file() else ""
        mk = MARKER.search(prompt)
        if mk:
            key, rnd, arm = mk.group(1).upper(), int(mk.group(2)), mk.group(3)
            change = None  # assigned in summarise, from the rounds in time order
        else:
            key, rnd, arm = None, 1, "unknown"
            change = f"legacy:{m.group(4)}:{legacy_change(prompt)}"
        items = findings(answer) if v == "BLOCK" else []
        reviews.append({"run": d.name, "when": when.isoformat(), "reviewer": m.group(2), "verdict": v,
                        "change": change, "key": key, "round": rnd, "arm": arm,
                        "findings": [classify(i) for i in items]})
    return reviews


def wilson(k, n, z=1.96):
    if n == 0:
        return (0.0, 0.0)
    p = k / n
    centre = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return (max(0.0, centre - half), min(1.0, centre + half))


def summarise(reviews):
    changes, latest, count = {}, {}, {}
    for r in sorted(reviews, key=lambda r: r["when"]):
        if r["change"] is None:  # marker run
            k = r["key"]
            if r["round"] == 1 or k not in latest:
                count[k] = count.get(k, 0) + 1
                latest[k] = f"key:{k}#{count[k]}"
            r["change"] = latest[k]
        c = changes.setdefault(r["change"], {"change": r["change"], "key": r["key"], "reviews": []})
        c["reviews"].append(r)
    out = []
    for c in changes.values():
        first = c["reviews"][0]
        complete = first["round"] == 1
        classes = {}
        for r in c["reviews"]:
            for f in r["findings"]:
                classes[f] = classes.get(f, 0) + 1
        out.append({"change": c["change"], "key": c["key"], "arm": first["arm"] if complete else "incomplete",
                    "rounds": len(c["reviews"]), "first_round": first["verdict"] if complete else None,
                    "first_run": first["run"], "findings": sum(classes.values()), "classes": classes})
    return sorted(out, key=lambda c: c["first_run"])


def table(changes, window):
    lines = [f"factory-reviews: {window}, {len(changes)} reviewed changes "
             "(arm unknown = no Factory marker: chores and older runs)", "",
             "| arm | changes | first-round PASS | rate | 95% CI (Wilson) | findings/change |",
             "|---|---|---|---|---|---|"]
    for arm in ("on", "off", "unknown"):
        group = [c for c in changes if c["arm"] == arm]
        if not group:
            continue
        n, k = len(group), sum(c["first_round"] == "PASS" for c in group)
        lo, hi = wilson(k, n)
        per = sum(c["findings"] for c in group) / n
        lines.append(f"| {arm} | {n} | {k}/{n} | {100 * k / n:.0f}% | {100 * lo:.0f}–{100 * hi:.0f}% | {per:.1f} |")
    totals = {}
    for c in changes:
        for name, count in c["classes"].items():
            totals[name] = totals.get(name, 0) + count
    if totals:
        lines += ["", "Findings by class (keyword guess): "
                  + ", ".join(f"{k} {v}" for k, v in sorted(totals.items(), key=lambda kv: -kv[1]))]
    incomplete = sum(c["arm"] == "incomplete" for c in changes)
    if incomplete:
        lines += ["", f"Left out of the rate: {incomplete} change(s) whose round 1 is outside the window or missing."]
    lines += ["", "| change | arm | rounds | first round | findings | classes |", "|---|---|---|---|---|---|"]
    for c in changes:
        name = c["key"] or c["change"].split(":", 2)[1]
        classes = ", ".join(f"{k} {v}" for k, v in sorted(c["classes"].items(), key=lambda kv: -kv[1]))
        lines.append(f"| {name} | {c['arm']} | {c['rounds']} | {c['first_round'] or '—'} | {c['findings']} "
                     f"| {classes or '—'} |")
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[2])
    ap.add_argument("days", nargs="?", type=int, default=7)
    ap.add_argument("--since", help="count runs from this date (the experiment's launch) instead of days")
    ap.add_argument("--runs", help="agent-run runs directory")
    ap.add_argument("--json", action="store_true", help="print the changes as JSON")
    ap.add_argument("--now", help=argparse.SUPPRESS)  # tests: fixed clock, YYYYMMDD-HHMMSS
    a = ap.parse_args(argv)
    now = datetime.strptime(a.now, "%Y%m%d-%H%M%S") if a.now else datetime.now()
    since = (now - timedelta(days=a.days)).replace(hour=0, minute=0, second=0, microsecond=0)
    if a.since:
        since = datetime.strptime(a.since, "%Y-%m-%d")
    changes = summarise(load(runs_root(a.runs), since))
    window = f"since {a.since}" if a.since else f"last {a.days} days"
    print(json.dumps(changes, indent=2) if a.json else table(changes, window))
    return 0


if __name__ == "__main__":
    sys.exit(main())
