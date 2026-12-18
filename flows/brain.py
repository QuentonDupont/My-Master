"""Brain — the clerk that keeps Claude's task folders in step with Jira.
Every 15 minutes.

    find_new_tickets -> write_inbox -> fetch_task_statuses -> write_task_statuses
        -> archive_done_tasks -> clear_handled_inbox -> build_dashboard

Folder-first workflow (board owner, 8 Dec 2026): the work lives in
~/Claude-Brain/work/<area>/<KEY>/ and is done in Claude Code sessions; My-Master
is slimmed to a clerk. This flow reads Jira only and writes only the brain's
00-inbox/ files, the jira_status / prdt_status / status fields of task READMEs,
and the generated dashboard (effect `brain`). It never writes to Jira.
18 Dec 2026 (board owner): it also keeps the vault tidy — a task folder that is done,
whose ticket is closed and that has not changed for ARCHIVE_AFTER_DAYS moves to
archive/YYYY-MM/work/<area>/, and an inbox file whose ticket has a folder or is closed
moves to archive/YYYY-MM/inbox/. Moves only; nothing is deleted or overwritten.

Context in (optional): reader, lookback_days.
"""
from __future__ import annotations

import datetime as dt
import pathlib
import subprocess
import sys

from core import brain, config, log
from core.flow import BRAIN, READ, Every, Flow, agent

LOG = log.get("brain")

#: Jira statuses that mean the ticket is finished. The task is marked done; a
#: person still archives the folder.
CLOSED = frozenset({"Live", "Done", "Closed", "Resolved", "Won't Do", "Cancelled", "Canceled",
                    "Closed - Won't Do"})
#: Days a finished task folder stays in work/ (so it can still be re-opened) before archiving.
ARCHIVE_AFTER_DAYS = 7


def _reader(ctx):
    if ctx.get("reader") is None:
        from core.jira_client import JiraReadClient
        ctx["reader"] = JiraReadClient()
    return ctx["reader"]


@agent("find_new_tickets", READ)
def find_new_tickets(ctx):
    """Recent open PESD1 tickets (not Crashlytics) that have no folder or inbox file yet."""
    days = int(ctx.get("lookback_days") or 14)
    # statusCategory, not status names: the real intake status is "Waiting Support",
    # and names drift; anything not in the Done category is open.
    jql = (f"project = PESD1 AND statusCategory != Done "
           f"AND created >= -{days}d ORDER BY created DESC")
    issues = _reader(ctx).search(jql, fields=["summary", "status", "priority", "labels", "created"])
    known = brain.known_keys()
    ctx["new_tickets"] = [
        i for i in issues
        if i["key"] not in known
        and not (i.get("fields", {}).get("summary") or "").startswith("[Crashlytics]")
    ]


@agent("write_inbox", BRAIN)
def write_inbox(ctx):
    """One 00-inbox/<KEY>.md per new ticket (dry run: count only)."""
    written = []
    for issue in ctx.get("new_tickets") or []:
        if ctx.execute:
            brain.write_inbox(issue, config.base_url())
        written.append(issue["key"])
    ctx["inbox_written"] = written


@agent("fetch_task_statuses", READ)
def fetch_task_statuses(ctx):
    """Current Jira status of every task folder's ticket and its PRDT clones."""
    tasks = brain.tasks()
    keys = {p.stem for p in brain.inbox_files()}
    for t in tasks:
        if t.get("key"):
            keys.add(t["key"])
        keys |= {k.strip() for k in (t.get("prdt") or "").split(",") if k.strip()}
    statuses: dict[str, str] = {}
    keys = sorted(k for k in keys if brain.KEY.match(k) and k.split("-")[0] in ("PESD1", "PRDT"))
    for i in range(0, len(keys), 50):
        chunk = keys[i:i + 50]
        jql = f"project in (PESD1, PRDT) AND key in ({', '.join(chunk)})"
        for issue in _reader(ctx).search(jql, fields=["status"]):
            statuses[issue["key"]] = issue["fields"]["status"]["name"]
    ctx["tasks"], ctx["statuses"] = tasks, statuses


@agent("write_task_statuses", BRAIN)
def write_task_statuses(ctx):
    """Refresh jira_status / prdt_status in each README; mark the task done when its ticket closed."""
    statuses = ctx.get("statuses") or {}
    changed = []
    today = dt.date.today().isoformat()
    for t in ctx.get("tasks") or []:
        key = t.get("key", "")
        if key not in statuses:
            continue
        updates = {"jira_status": statuses[key]}
        prdt = [k.strip() for k in (t.get("prdt") or "").split(",") if k.strip()]
        if prdt:
            updates["prdt_status"] = ", ".join(statuses.get(k, "?") for k in prdt)
        if statuses[key] in CLOSED and t.get("status") != "done":
            updates["status"], updates["waiting_on"] = "done", ""
        if all(t.get(k) == v for k, v in updates.items()):
            continue
        updates["updated"] = today
        if ctx.execute:
            brain.set_fields(pathlib.Path(t["_path"]), updates)
        changed.append(key)
    ctx["tasks_updated"] = changed


@agent("archive_done_tasks", BRAIN)
def archive_done_tasks(ctx):
    """Move finished folders (done + ticket closed + unchanged for ARCHIVE_AFTER_DAYS) to archive/."""
    statuses = ctx.get("statuses") or {}
    cutoff = dt.date.today() - dt.timedelta(days=ARCHIVE_AFTER_DAYS)
    moved = []
    for t in brain.tasks():
        if t.get("status") != "done":
            continue
        key = t.get("key", "")
        closed = statuses.get(key, t.get("jira_status", "")) in CLOSED
        try:
            updated = dt.date.fromisoformat((t.get("updated") or "")[:10])
        except ValueError:
            updated = dt.date.today()
        if not closed or updated > cutoff:
            continue
        if ctx.execute and brain.archive_task(pathlib.Path(t["_path"])) is None:
            continue  # an archived copy already exists: leave it for a person
        moved.append(key)
    ctx["archived"] = moved


@agent("clear_handled_inbox", BRAIN)
def clear_handled_inbox(ctx):
    """Move inbox files whose ticket has a task folder or is closed to archive/<month>/inbox/."""
    statuses = ctx.get("statuses") or {}
    folders = brain.folder_keys()
    cleared = []
    for path in brain.inbox_files():
        key = path.stem
        if key in folders or statuses.get(key, "") in CLOSED:
            if ctx.execute and brain.archive_inbox(path) is None:
                continue
            cleared.append(key)
    ctx["inbox_cleared"] = cleared


@agent("build_dashboard", BRAIN)
def build_dashboard(ctx):
    """Rebuild dashboard.md + the generated block in open-items.md (the brain's own tool)."""
    tool = brain.root() / "tools" / "build_dashboard.py"
    if not tool.exists():
        ctx["dashboard"] = "skipped: tools/build_dashboard.py not in the brain yet"
        return
    if not ctx.execute:
        ctx["dashboard"] = "dry run"
        return
    out = subprocess.run([sys.executable, str(tool)], capture_output=True, text=True, timeout=120)
    if out.returncode != 0:
        raise RuntimeError(f"build_dashboard failed: {out.stderr[-300:]}")
    ctx["dashboard"] = out.stdout.strip()
    LOG.info("brain.run", inbox=ctx.get("inbox_written"), updated=ctx.get("tasks_updated"),
             archived=ctx.get("archived"), inbox_cleared=ctx.get("inbox_cleared"),
             dashboard=ctx["dashboard"])


BRAIN_FLOW = Flow(
    "brain",
    [find_new_tickets, write_inbox, fetch_task_statuses, write_task_statuses,
     archive_done_tasks, clear_handled_inbox, build_dashboard],
    triggers=[Every(900)],
    doc="Clerk: new PESD1 tickets -> brain inbox; Jira statuses -> task folders; "
        "archive finished folders + handled inbox files; rebuild dashboard.",
    live_when_scheduled=True,
    timeout_seconds=600,
)

FLOWS = (BRAIN_FLOW,)
