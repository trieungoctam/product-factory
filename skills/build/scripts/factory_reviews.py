"""factory-reviews (implementation of the factory-reviews wrapper)

factory-reviews [days=7] [--since YYYY-MM-DD] [--runs DIR] [--state DIR] [--json]

First-round cross-model review PASS rate, per `lessons` arm, from agent-run's run logs (standard library only).

A review run is an agent-run `read` run whose answer starts with PASS or BLOCK, after any headings, blank
lines or bold, and that did not time out. The answer is last.md, or stdout.txt for agents other than Codex (as agent-run reads it).
Runs are grouped into changes, in time order:
- with the marker line the review prompt carries (templates/review-prompt.md), `Factory: key=<KEY> round=<n>`
  (older prompts also carried `lessons=<on|off>`): a round 1 starts a new change for that key (a reworked
  issue is a new change), a later round joins the key's latest change. A change whose round 1 is not in the
  window or not on disk is counted as incomplete and left out of the rate, never as a first-round result.
- without a marker (runs from before the marker existed): by the run's directory name plus the first sentence
  of the prompt's "Change" paragraph. Arm: `unknown`.
The arm of a change comes from the first start record of its key in $FACTORY_STATE_DIR/arms/<key>, written by
factory-start; the review prompt does not carry it, so the reviewer cannot see it. Without a record, an old
marker's `lessons=` is used, else the arm is `unknown`. A change passes on the first round when its round-1 review
says PASS. Findings are the list items and `file:line — problem — fix` lines of BLOCK answers; their class is
a rough keyword guess, for spotting a class that keeps coming back.

The experiment section (06 Experiment plan of the DYN Teach ticket) counts by intention to treat: every key whose
first start record falls in the window with a random arm (`forced=no`) is eligible, whether or not it reached
a review. It passes when the round 1 of its first change says PASS; no round-1 review counts as not PASS.
Writer time per key is the sum of its `work` runs (worktree named after the key), each from the time in the
run's name to the last write in its folder.

Runs live in $AGENT_RUN_LOGS, else $XDG_STATE_HOME/agent-run/runs (default ~/.local/state/agent-run/runs).
Start records live in $FACTORY_STATE_DIR/arms, else $XDG_STATE_HOME/product-factory/arms.
"""
import argparse
import json
import math
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

RUN_DIR = re.compile(r"^(\d{8}-\d{6})-\d+-(.+?)-(read|edit|work)-(.+)$")
MARKER = re.compile(r"^Factory:\s*key=(\S+)\s+round=(\d+)(?:\s+lessons=(on|off))?\b", re.M)
VERDICT = re.compile(r"^\W*(PASS|BLOCK)\b")
# A review that names the arm or the writer's lessons may have seen them (PR body, worker report): a blinding check.
ARM_WORDS = re.compile(r"pre-review|lessons\.md|lessons\s*[=:]\s*(?:on|off)\b|\blessons arm\b|\bL\d+ (?:done|n/a)\b",
                       re.I)
TIMED_OUT = re.compile(r"^timed out after \d+s$", re.M)  # agent-run appends this to stderr.txt on a timeout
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


def state_root(arg):
    if arg:
        return Path(arg)
    if os.environ.get("FACTORY_STATE_DIR"):
        return Path(os.environ["FACTORY_STATE_DIR"])
    return Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state")) / "product-factory"


def norm_key(key):
    """factory-start's file name for a key: lower case, anything but a-z, 0-9 and '-' becomes '-'."""
    return re.sub(r"[^a-z0-9-]", "-", key.lower())


def parse_record(line):
    return dict(tok.split("=", 1) for tok in line.split() if "=" in tok)


def parse_records(text):
    """Start records in file order. A record is one line (`started=… lessons=… forced=… branch=…`); the first
    format wrote one field per line, so lines that are not a whole record are merged until they are."""
    records, partial = [], {}
    for line in text.splitlines():
        fields = parse_record(line)
        if not fields:
            continue
        if "started" in fields and "lessons" in fields:
            if partial:
                records.append(partial)
                partial = {}
            records.append(fields)
            continue
        partial.update(fields)
        if "started" in partial and "lessons" in partial:
            records.append(partial)
            partial = {}
    if partial:
        records.append(partial)
    return records


def load_arms(state):
    """key -> start records in file order."""
    arms = {}
    d = state / "arms"
    for f in sorted(d.iterdir()) if d.is_dir() else []:
        if f.is_file():
            records = parse_records(f.read_text(encoding="utf-8", errors="replace"))
            if records:
                arms[f.name] = records
    return arms


def started_at(record):
    """The start time in local time (factory-start writes UTC; run names and --since are local)."""
    try:
        utc = datetime.strptime(record.get("started", ""), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return None
    return utc.astimezone().replace(tzinfo=None)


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


def run_minutes(d, when):
    """Wall time of a run: from the time in its name to the last change in its folder. agent-run deletes the
    run's stdin.txt after the agent exits, which updates the folder's own mtime, so a run that failed without
    writing anything still ends at its exit."""
    last = max([d.stat().st_mtime] + [f.stat().st_mtime for f in d.iterdir() if f.is_file()])
    return max(0.0, (datetime.fromtimestamp(last) - when).total_seconds() / 60)


def load_work(root, since):
    """worktree folder name -> minutes of every `work` run from `since` on."""
    work = {}
    for d in sorted(root.iterdir()) if root.is_dir() else []:
        m = RUN_DIR.match(d.name)
        if not m or m.group(3) != "work":
            continue
        when = datetime.strptime(m.group(1), "%Y%m%d-%H%M%S")
        if when >= since:
            work[m.group(4)] = work.get(m.group(4), 0.0) + run_minutes(d, when)
    return work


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
        err = d / "stderr.txt"
        if err.is_file() and TIMED_OUT.search(err.read_text(encoding="utf-8", errors="replace")):
            continue  # agent-run treats a timed-out run as failed, whatever it printed: rerun it
        prompt_file = d / "prompt.md"
        prompt = prompt_file.read_text(encoding="utf-8", errors="replace") if prompt_file.is_file() else ""
        mk = MARKER.search(prompt)
        if mk:
            key, rnd, arm = mk.group(1).upper(), int(mk.group(2)), mk.group(3) or "unknown"
            change = None  # assigned in summarise, from the rounds in time order
        else:
            key, rnd, arm = None, 1, "unknown"
            change = f"legacy:{m.group(4)}:{legacy_change(prompt)}"
        items = findings(answer) if v == "BLOCK" else []
        mentions_arm = bool(ARM_WORDS.search(answer))
        reviews.append({"run": d.name, "when": when.isoformat(), "reviewer": m.group(2), "verdict": v,
                        "change": change, "key": key, "round": rnd, "arm": arm,
                        "findings": [classify(i) for i in items], "mentions_arm": mentions_arm})
    return reviews


def wilson(k, n, z=1.96):
    if n == 0:
        return (0.0, 0.0)
    p = k / n
    centre = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return (max(0.0, centre - half), min(1.0, centre + half))


def summarise(reviews, arms=None):
    arms = arms or {}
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
        arm = first["arm"]
        records = arms.get(norm_key(c["key"])) if c["key"] else None
        if records and records[0].get("lessons") in ("on", "off"):
            arm = records[0]["lessons"]
        out.append({"change": c["change"], "key": c["key"], "arm": arm if complete else "incomplete",
                    "round1_mentions_arm": bool(complete and first["mentions_arm"]),
                    "rounds": len(c["reviews"]), "first_round": first["verdict"] if complete else None,
                    "first_run": first["run"], "findings": sum(classes.values()), "classes": classes})
    return sorted(out, key=lambda c: c["first_run"])


LOG_DAYS_NEEDED = 120  # 13 weeks of enrollment plus 14 days to the readout, with margin


def median(xs):
    xs = sorted(xs)
    if not xs:
        return None
    mid = len(xs) // 2
    return xs[mid] if len(xs) % 2 else (xs[mid - 1] + xs[mid]) / 2


def experiment(changes, arms, work, since):
    """Intention to treat over the keys first started in the window (06 Experiment plan)."""
    first_change = {}
    for c in changes:  # in time order: the key's first change with a round-1 verdict decides
        if c["key"] and c["first_round"]:
            first_change.setdefault(norm_key(c["key"]), c)
    keys, excluded, deviations = [], [], []
    for key, records in sorted(arms.items()):
        start = started_at(records[0])
        if start is None or start < since:
            continue
        arm = records[0].get("lessons")
        if records[0].get("forced") != "no" or arm not in ("on", "off"):
            excluded.append({"key": key, "why": f"forced={records[0].get('forced', 'missing')}"})
            continue
        if any(r.get("lessons") != arm for r in records[1:]):
            deviations.append({"key": key, "arms": [r.get("lessons") for r in records]})
        c = first_change.get(key)
        reached = bool(c and c["first_round"])
        keys.append({"key": key, "arm": arm, "reached_round1": reached,
                     "first_round": c["first_round"] if reached else None,
                     "round1_mentions_arm": bool(reached and c["round1_mentions_arm"]),
                     "writer_minutes": round(work.get(key, 0.0), 1)})
    arms_out = {}
    for arm in ("on", "off"):
        group = [k for k in keys if k["arm"] == arm]
        n, k = len(group), sum(g["first_round"] == "PASS" for g in group)
        lo, hi = wilson(k, n)
        minutes = median([g["writer_minutes"] for g in group])
        arms_out[arm] = {"eligible": n, "reached_round1": sum(g["reached_round1"] for g in group), "pass": k,
                         "ci95": [round(lo, 4), round(hi, 4)], "writer_minutes_median": minutes}
    return {"since": since.strftime("%Y-%m-%d"), "arms": arms_out, "keys": keys, "excluded": excluded,
            "deviations": deviations, "mentions_arm": [k["key"] for k in keys if k["round1_mentions_arm"]],
            "log_days": log_days()}


def log_days():
    """agent-run deletes run logs older than AGENT_RUN_LOG_DAYS (default 14)."""
    try:
        return int(os.environ.get("AGENT_RUN_LOG_DAYS", "14"))
    except ValueError:
        return 14


def experiment_table(exp):
    lines = [f"Experiment (intention to treat): keys first started since {exp['since']} with a random arm", "",
             "| arm | eligible | reached round 1 | first-round PASS | rate | 95% CI (Wilson) | writer min (median) |",
             "|---|---|---|---|---|---|---|"]
    for arm, a in exp["arms"].items():
        n = a["eligible"]
        rate = f"{100 * a['pass'] / n:.0f}%" if n else "—"
        ci = f"{100 * a['ci95'][0]:.0f}–{100 * a['ci95'][1]:.0f}%" if n else "—"
        wm = "—" if a["writer_minutes_median"] is None else f"{a['writer_minutes_median']:.1f}"
        lines.append(f"| {arm} | {n} | {a['reached_round1']}/{n} | {a['pass']}/{n} | {rate} | {ci} | {wm} |")
    if exp["deviations"]:
        lines += ["", "Deviations (a retry with another arm; counted in the first arm): "
                  + ", ".join(f"{d['key']} {'/'.join(map(str, d['arms']))}" for d in exp["deviations"])]
    if exp["mentions_arm"]:
        lines += ["", "Round-1 reviews that mention the lessons or the Pre-review (check blinding): "
                  + ", ".join(exp["mentions_arm"])]
    if exp["log_days"] < LOG_DAYS_NEEDED:
        lines += ["", f"Warning: AGENT_RUN_LOG_DAYS is {exp['log_days']} here; agent-run deletes older runs, so set it "
                  f"to {LOG_DAYS_NEEDED} or more wherever agent-run runs, for as long as the experiment lasts."]
    if exp["excluded"]:
        lines += ["", "Not eligible (forced arm or no forced field): "
                  + ", ".join(f"{e['key']} ({e['why']})" for e in exp["excluded"])]
    return "\n".join(lines)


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
    ap.add_argument("--state", help="factory state directory (holds arms/)")
    ap.add_argument("--json", action="store_true", help="print the changes as JSON")
    ap.add_argument("--experiment", action="store_true",
                    help="with --json: print the experiment section (intention to treat) instead of the changes")
    ap.add_argument("--now", help=argparse.SUPPRESS)  # tests: fixed clock, YYYYMMDD-HHMMSS
    a = ap.parse_args(argv)
    now = datetime.strptime(a.now, "%Y%m%d-%H%M%S") if a.now else datetime.now()
    since = (now - timedelta(days=a.days)).replace(hour=0, minute=0, second=0, microsecond=0)
    if a.since:
        since = datetime.strptime(a.since, "%Y-%m-%d")
    root, arms = runs_root(a.runs), load_arms(state_root(a.state))
    changes = summarise(load(root, since), arms)
    exp = experiment(changes, arms, load_work(root, since), since)
    window = f"since {a.since}" if a.since else f"last {a.days} days"
    if a.json:
        print(json.dumps(exp if a.experiment else changes, indent=2))
    else:
        print(table(changes, window) + "\n\n" + experiment_table(exp))
    return 0


if __name__ == "__main__":
    sys.exit(main())
