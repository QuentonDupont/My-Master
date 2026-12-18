"""Requester email — fill PESD1's "Requester Email" field from the issue-reporting form.
Every 30 minutes.

    load_form_rows -> find_tickets_missing_email -> match_requesters
        -> write_requester_email -> report_requester_email

Board owner, 18 Dec 2026: "let us add a new flow where we add in the users email to
the PESD1 tickets as well ... map the request by searching the jira ticket title or
description then find the users email there." The form creates every ticket under the
owner's account, so the requester's email exists only in the form's response sheet
(core/form_sheet.py). The write is CLAUDE.md invariant 1's third exception:
- only the configured requester field (customfield_10304), only on PESD1,
  only while it is empty — never overwritten, never another field
- only `high` matches (same title + submitted within 10 minutes of creation,
  one email); `medium` / `unknown` are reported for a person, never written

Context in (optional): lookback_days (default 30), tickets (explicit keys), reader, writer.
"""
from __future__ import annotations

from core import config, form_sheet, log, requester
from core.flow import JIRA_WRITE, READ, Every, Flow, agent

LOG = log.get("requester_email")


def _field() -> str:
    return config.boards()["intake"]["requester_email_field"]


def _empty(value) -> bool:
    if isinstance(value, dict):
        value = value.get("value") or value.get("emailAddress")
    return not (value or "").strip() if isinstance(value, str) or value is None else False


@agent("load_form_rows", READ)
def load_form_rows(ctx):
    """Read the form responses (Sheets API, or FORM_SHEET_CSV)."""
    rows = ctx.get("form_rows")
    if rows is None:
        rows = form_sheet.load_rows()
    if not rows:
        ctx["report"] = {"error": "form sheet unavailable: run tools/gmail_oauth_setup.py --sheets "
                                  "or set FORM_SHEET_CSV"}
        ctx.stop("form sheet unavailable")
    ctx["form_rows"] = rows


@agent("find_tickets_missing_email", READ)
def find_tickets_missing_email(ctx):
    """Recent PESD1 tickets (not Crashlytics) whose Requester Email is still empty."""
    if ctx.get("reader") is None:
        from core.jira_client import JiraReadClient
        ctx["reader"] = JiraReadClient()
    field = _field()
    keys = ctx.get("tickets")
    if keys:
        jql = f"project = PESD1 AND key in ({', '.join(keys)})"
    else:
        days = int(ctx.get("lookback_days") or 30)
        jql = f"project = PESD1 AND created >= -{days}d ORDER BY created DESC"
    issues = ctx["reader"].search(jql, fields=["summary", "description", "created", field])
    ctx["candidates"] = [
        i for i in issues
        if _empty((i.get("fields") or {}).get(field))
        and not ((i.get("fields") or {}).get("summary") or "").startswith("[Crashlytics]")
    ]


@agent("match_requesters", READ)
def match_requesters(ctx):
    """Match each ticket to its form response (requester.match_form)."""
    rows = ctx["form_rows"]
    ctx["matches"] = [(i, requester.match_form(i, rows)) for i in ctx.get("candidates") or []]


@agent("write_requester_email", JIRA_WRITE)
def write_requester_email(ctx):
    """Write high-confidence emails into the empty Requester Email field (dry run: list only)."""
    field = _field()
    written, would = [], []
    writer = ctx.get("writer")
    if writer is None and ctx.execute:
        from core.jira_client import JiraWriteClient
        writer = JiraWriteClient(execute=True)
    for issue, match in ctx.get("matches") or []:
        if match.confidence != "high" or not match.email:
            continue
        if not _empty((issue.get("fields") or {}).get(field)):
            continue  # filled since we read it: never overwrite
        if ctx.execute:
            writer.set_requester_email(issue["key"], field, match.email)
            written.append((issue["key"], match.email))
            LOG.info("requester_email.written", ticket=issue["key"])
        else:
            would.append((issue["key"], match.email))
    ctx["written"], ctx["would_write"] = written, would


@agent("report_requester_email", READ)
def report_requester_email(ctx):
    """Summary: written, review (medium), unknown."""
    matches = ctx.get("matches") or []
    ctx["report"] = {
        "candidates": len(ctx.get("candidates") or []),
        "written": [k for k, _ in ctx.get("written") or []],
        "would_write": [k for k, _ in ctx.get("would_write") or []],
        "review": [{"ticket": i["key"], "email": m.email,
                    "form_title": m.matched_row.get("Title")}
                   for i, m in matches if m.confidence == "medium"],
        "unknown": [i["key"] for i, m in matches if m.confidence == "unknown"],
    }


REQUESTER_EMAIL = Flow(
    "requester-email",
    [load_form_rows, find_tickets_missing_email, match_requesters,
     write_requester_email, report_requester_email],
    triggers=[Every(1800)],
    doc="Fill PESD1 Requester Email from the issue-reporting form (high matches, empty field only).",
    live_when_scheduled=True,
    timeout_seconds=600,
)

FLOWS = (REQUESTER_EMAIL,)
