"""The task brain (~/Claude-Brain) as seen by the clerk.

Folder-first workflow, agreed with the board owner on 8 Dec 2026: every task
lives in `work/<area>/<KEY>/README.md` in Claude's Obsidian vault, with its state
in simple `key: "value"` frontmatter lines. This module only:

* lists task folders and reads their frontmatter;
* rewrites named frontmatter fields in place (never the body);
* writes one `00-inbox/<KEY>.md` file per new ticket.

It never deletes, moves or touches any other file in the vault.
"""
from __future__ import annotations

import datetime as dt
import pathlib
import re

from core import config

FIELD = re.compile(r'^([a-z_]+):\s*"?(.*?)"?\s*$')
KEY = re.compile(r"^[A-Z][A-Z0-9]+-\d+$")


def root() -> pathlib.Path:
    return config.BRAIN_DIR


def _split(text: str) -> tuple[str, str] | None:
    if not text.startswith("---\n"):
        return None
    end = text.find("\n---", 4)
    if end == -1:
        return None
    return text[4:end], text[end:]


def read_frontmatter(path: pathlib.Path) -> dict[str, str]:
    parts = _split(path.read_text(encoding="utf-8"))
    data: dict[str, str] = {}
    if parts:
        for line in parts[0].splitlines():
            m = FIELD.match(line)
            if m:
                data[m.group(1)] = m.group(2)
    return data


def tasks() -> list[dict]:
    """Every work/**/README.md whose frontmatter says `type: "task"`, with its path."""
    out = []
    work = root() / "work"
    if not work.is_dir():
        return out
    for readme in sorted(work.rglob("README.md")):
        fm = read_frontmatter(readme)
        if fm.get("type") == "task":
            fm["_path"] = str(readme)
            out.append(fm)
    return out


def set_fields(path: pathlib.Path, updates: dict[str, str]) -> bool:
    """Rewrite the named frontmatter fields (adding missing ones). True if the file changed."""
    text = path.read_text(encoding="utf-8")
    parts = _split(text)
    if not parts:
        return False
    head, rest = parts
    lines = head.splitlines()
    seen = set()
    for i, line in enumerate(lines):
        m = FIELD.match(line)
        if m and m.group(1) in updates:
            lines[i] = f'{m.group(1)}: "{_clean(updates[m.group(1)])}"'
            seen.add(m.group(1))
    lines += [f'{k}: "{_clean(v)}"' for k, v in updates.items() if k not in seen]
    new = "---\n" + "\n".join(lines) + rest
    if new == text:
        return False
    path.write_text(new, encoding="utf-8")
    return True


def _clean(value) -> str:
    return str(value if value is not None else "").replace('"', "'").replace("\n", " ")


def known_keys() -> set[str]:
    """Keys that already have a task folder (work/ or archive/) or an inbox file."""
    keys: set[str] = set()
    for sub in ("work", "archive"):
        base = root() / sub
        if base.is_dir():
            keys |= {p.name for p in base.rglob("*") if p.is_dir() and KEY.match(p.name)}
    inbox = root() / "00-inbox"
    if inbox.is_dir():
        keys |= {p.stem for p in inbox.glob("*.md") if KEY.match(p.stem)}
    return keys


def write_inbox(issue: dict, base_url: str = "") -> pathlib.Path:
    """One inbox file for a new ticket. Never overwrites an existing one."""
    key = issue["key"]
    f = issue.get("fields", {})
    inbox = root() / "00-inbox"
    inbox.mkdir(parents=True, exist_ok=True)
    path = inbox / f"{key}.md"
    if path.exists():
        return path
    today = dt.date.today().isoformat()
    labels = ", ".join(f.get("labels") or [])
    body = (
        "---\n"
        'type: "inbox"\n'
        f'key: "{key}"\n'
        f'title: "{_clean(f.get("summary"))}"\n'
        f'jira_status: "{_clean((f.get("status") or {}).get("name"))}"\n'
        f'priority: "{_clean((f.get("priority") or {}).get("name"))}"\n'
        f'created: "{_clean((f.get("created") or "")[:10])}"\n'
        f'labels: "{_clean(labels)}"\n'
        f'added: "{today}"\n'
        "---\n"
        f"# {key} — {f.get('summary', '')}\n\n"
        f"Jira: {base_url.rstrip('/')}/browse/{key}\n\n"
        "Added by the My-Master clerk (brain flow). Run `/work " + key + "` to turn this into a task folder.\n"
    )
    path.write_text(body, encoding="utf-8")
    return path
