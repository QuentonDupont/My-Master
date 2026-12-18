"""Where tickets come from. Read-only by construction.

`JiraTicketSource` is the real one. `FileTicketSource` reads a jsonl of issues so
the whole pipeline can run offline against tests/fixtures — same shape, no token.
"""
from __future__ import annotations

import functools
import json
from pathlib import Path

from core import config, log
from core.jira_client import JiraReadClient

LOG = log.get("source")

FIELDS = ["summary", "description", "status", "created", "updated", "reporter",
          "assignee", "labels", "components", "priority", "issuetype", "comment",
          "attachment"]


class TicketSource:
    def open_tickets(self) -> list[dict]:
        raise NotImplementedError

    def get(self, key: str) -> dict:
        raise NotImplementedError


class JiraTicketSource(TicketSource):
    def __init__(self, client: JiraReadClient | None = None) -> None:
        self.client = client or JiraReadClient()

    def open_tickets(self) -> list[dict]:
        intake = config.boards()["intake"]
        extra = intake.get("requester_email_field")
        jql = (f'project = {intake["project"]} AND status = "{intake["open_status"]}" '
               f"ORDER BY created ASC")
        fields = (FIELDS + ([extra] if extra else [])
                  + list(intake.get("form_fields") or {}))
        issues = self.client.search(jql, fields=fields)
        LOG.info("source.jira", count=len(issues))
        return issues

    def get(self, key: str) -> dict:
        return self.client.issue(key)


class KeyTicketSource(TicketSource):
    """Named tickets, whatever lane they are sitting in.

    The intake source only sees `open_status`, which is right for the standing
    poll: a ticket someone already moved on is not new work. But it means a
    ticket parked in Blocked can never be looked at again, and PESD1 has eleven
    of those, the oldest untouched for 454 days — several needing an answer
    rather than a developer.

    Scope is unchanged: keys outside allowed_projects are refused here, not
    filtered quietly, because asking for one is a mistake worth seeing.
    """

    def __init__(self, keys: list[str], client: JiraReadClient | None = None) -> None:
        allowed = set(config.allowed_projects())
        self.keys = [k.strip().upper() for k in keys if k.strip()]
        bad = [k for k in self.keys if k.split("-")[0] not in allowed]
        if bad:
            raise ValueError(
                f"out of scope: {', '.join(bad)} — boards.yml allows "
                f"{', '.join(sorted(allowed))}")
        self.client = client or JiraReadClient()

    def open_tickets(self) -> list[dict]:
        issues = []
        for key in self.keys:
            try:
                issues.append(self.client.issue(key))
            except Exception as exc:
                LOG.warn("source.key_failed", ticket=key, error=str(exc)[:120])
        LOG.info("source.keys", requested=len(self.keys), found=len(issues))
        return issues

    def get(self, key: str) -> dict:
        return self.client.issue(key)


class FileTicketSource(TicketSource):
    """Offline source. Also used by the tests."""

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)

    def _load(self) -> list[dict]:
        return [json.loads(line) for line in
                self.path.read_text(encoding="utf-8").splitlines() if line.strip()]

    def open_tickets(self) -> list[dict]:
        open_status = config.boards()["intake"]["open_status"]
        issues = [i for i in self._load()
                  if ((i.get("fields", {}).get("status") or {}).get("name")
                      == open_status)]
        LOG.info("source.file", path=str(self.path), count=len(issues))
        return issues

    def get(self, key: str) -> dict:
        for issue in self._load():
            if issue["key"] == key:
                return issue
        raise KeyError(key)


def comment_count(issue: dict, ignore_account: str | None = None) -> int:
    """Number of comments on the issue, leaving out those by `ignore_account`."""
    comments = ((issue.get("fields", {}) or {}).get("comment", {}) or {}).get("comments", []) or []
    if not ignore_account:
        return len(comments)
    return sum(1 for c in comments
               if ((c or {}).get("author") or {}).get("accountId") != ignore_account)


@functools.lru_cache(maxsize=1)
def _own_account() -> str | None:
    """The Jira account My-Master (and the Claude sessions) post with.

    Its comments (internal RCAs, replies) are ours, not new input from the requester,
    so they must not re-open a ticket for intake. JIRA_ACCOUNT_ID wins; otherwise ask
    Jira once. None (offline, no token) means every comment counts, as before.
    """
    pinned = config.env("JIRA_ACCOUNT_ID")
    if pinned:
        return pinned
    try:
        return (JiraReadClient().myself() or {}).get("accountId") or None
    except Exception as exc:  # offline or no token: fall back to counting everything
        LOG.info("source.own_account_unknown", error=str(exc)[:200])
        return None


def own_comment_free_count(issue: dict) -> int:
    """comment_count without our own account's comments (used for the content hash)."""
    return comment_count(issue, ignore_account=_own_account())
