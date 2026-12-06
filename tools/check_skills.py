#!/usr/bin/env python3
"""Static checks every skill in skills/ must pass. Standard library only; runs in CI.

  python3 tools/check_skills.py
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NAME = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
CLASSES = {"explicit", "implicit", "lookalike", "unrelated"}
# Things that must never ship in a public skill: home paths, private tracker keys, e-mail addresses.
# example.com/.org/.net are reserved for documentation (RFC 2606), so test fixtures may use them.
LEAKS = re.compile(r"/Users/[^/\s]+|/home/[^/\s]+|"
                   r"[\w.+-]+@(?!users\.noreply\.github\.com|example\.(?:com|org|net)\b)[\w-]+\.(com|net|org|io|vn)\b")


def frontmatter(text: str) -> dict:
    if not text.startswith("---\n"):
        return {}
    end = text.find("\n---", 4)
    fields = {}
    for line in text[4:end].splitlines():
        if ":" in line and not line.startswith(" "):
            key, value = line.split(":", 1)
            fields[key.strip()] = value.strip().strip('"')
    return fields


def check(skill: Path) -> list[str]:
    errors = []
    md = skill / "SKILL.md"
    if not md.is_file():
        return [f"{skill.name}: missing SKILL.md"]
    text = md.read_text(encoding="utf-8")
    fm = frontmatter(text)
    if fm.get("name") != skill.name:
        errors.append(f"{skill.name}: frontmatter name must equal the folder name")
    if not NAME.match(skill.name):
        errors.append(f"{skill.name}: name must be lowercase words joined by hyphens")
    desc = fm.get("description", "")
    if not 80 <= len(desc) <= 1024:
        errors.append(f"{skill.name}: description must be 80-1024 characters (is {len(desc)})")
    if "Use when" not in desc:
        errors.append(f"{skill.name}: description must say when to use it ('Use when ...')")
    ui = skill / "agents" / "openai.yaml"
    if ui.is_file():
        m = re.search(r'^\s*short_description:\s*"([^"]*)"', ui.read_text(encoding="utf-8"), re.M)
        if not m or not 25 <= len(m.group(1)) <= 64:
            errors.append(f"{skill.name}: agents/openai.yaml short_description must be 25-64 characters "
                          f"(Codex limit; is {len(m.group(1)) if m else 'missing'})")
    if len(text.splitlines()) > 500:
        errors.append(f"{skill.name}: SKILL.md over 500 lines; move detail to references/")
    for link in re.findall(r"\]\(((?!https?://|#)[^)]+)\)", text):
        if not (skill / link.split("#")[0]).exists():
            errors.append(f"{skill.name}: broken link {link}")

    triggers = skill / "evals" / "triggers.jsonl"
    if not triggers.is_file():
        errors.append(f"{skill.name}: missing evals/triggers.jsonl")
    else:
        seen = set()
        for n, line in enumerate(triggers.read_text(encoding="utf-8").splitlines(), start=1):
            if not line.strip():
                continue
            try:
                case = json.loads(line)
            except json.JSONDecodeError as e:
                errors.append(f"{skill.name}: triggers.jsonl:{n}: {e}")
                continue
            if case.get("class") not in CLASSES or not case.get("prompt"):
                errors.append(f"{skill.name}: triggers.jsonl:{n}: needs prompt and class in {sorted(CLASSES)}")
            seen.add(case.get("class"))
        if seen & CLASSES != CLASSES:
            errors.append(f"{skill.name}: triggers.jsonl needs every class; missing {sorted(CLASSES - seen)}")

    for f in skill.rglob("*"):
        if f.is_file() and f.suffix in {".md", ".py", ".sh", ".json", ".jsonl", ".yaml", ".yml", ""}:
            try:
                body = f.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
            m = LEAKS.search(body)
            if m:
                errors.append(f"{f.relative_to(ROOT)}: looks private: {m.group(0)}")
    return errors


def main() -> int:
    skills = sorted(p for p in (ROOT / "skills").iterdir() if p.is_dir())
    errors = [e for s in skills for e in check(s)]
    for e in errors:
        print(f"error: {e}")
    print(f"{len(skills)} skills checked, {len(errors)} errors")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
