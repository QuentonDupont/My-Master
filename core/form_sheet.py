"""The PESD issue-reporting Google Form's responses — who asked for each ticket.

The form creates every PESD1 ticket under the board owner's account, so the Jira
reporter is never the requester. The person's email is only in the form's response
sheet ("PESD Issue Reporting Form (Responses)", tab "Form Responses 1"):
Timestamp, Title, Description, ..., Email Address, ...

Read path, in order:
  1. Google Sheets API with a read-only OAuth refresh token (FORM_SHEET_OAUTH_REFRESH_TOKEN,
     client = GMAIL_OAUTH_CLIENT_ID / _SECRET). Mint it once with
     `python3 tools/gmail_oauth_setup.py --sheets`.
  2. A CSV export at FORM_SHEET_CSV (offline runs and tests).
Nothing configured -> [] and the caller reports that the sheet is unavailable.
"""
from __future__ import annotations

import csv
import datetime as dt
import json
import urllib.parse
import urllib.request
from pathlib import Path

from core import config, gmail_oauth, log

LOG = log.get("form_sheet")

DEFAULT_SHEET_ID = "16wkf3rnERCxEV_ri-9bf4euIWjViVcoFq3LJ2yrgRSw"
DEFAULT_RANGE = "Form Responses 1!A:M"
SHEETS_SCOPE = "https://www.googleapis.com/auth/spreadsheets.readonly"


def _settings() -> dict:
    return (config.boards().get("intake") or {}).get("form_sheet") or {}


def parse_timestamp(value: str) -> dt.datetime | None:
    """Form timestamps are Bangkok local time, e.g. 12/15/2026 17:14:31."""
    value = (value or "").strip()
    for fmt in ("%m/%d/%Y %H:%M:%S", "%m/%d/%Y %H:%M", "%Y-%m-%d %H:%M:%S"):
        try:
            return dt.datetime.strptime(value, fmt)
        except ValueError:
            continue
    return None


def _rows_from_values(values: list[list[str]]) -> list[dict]:
    if not values:
        return []
    header = [h.strip() for h in values[0]]
    rows = []
    for raw in values[1:]:
        row = {header[i]: (raw[i] if i < len(raw) else "") for i in range(len(header)) if header[i]}
        row["_submitted"] = parse_timestamp(row.get("Timestamp", ""))
        if row["_submitted"] is not None:
            rows.append(row)
    return rows


def _from_api() -> list[dict] | None:
    client_id = config.env("GMAIL_OAUTH_CLIENT_ID")
    secret = config.env("GMAIL_OAUTH_CLIENT_SECRET")
    refresh = config.env("FORM_SHEET_OAUTH_REFRESH_TOKEN")
    if not (client_id and secret and refresh):
        return None
    s = _settings()
    sheet_id = s.get("id") or DEFAULT_SHEET_ID
    rng = urllib.parse.quote(s.get("range") or DEFAULT_RANGE)
    token = gmail_oauth.refresh_access_token(client_id, secret, refresh)
    req = urllib.request.Request(
        f"https://sheets.googleapis.com/v4/spreadsheets/{sheet_id}/values/{rng}")
    req.add_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(req, timeout=30) as resp:
        return _rows_from_values(json.loads(resp.read().decode("utf-8")).get("values") or [])


def _from_csv(path: str) -> list[dict]:
    p = Path(path)
    if not p.is_absolute():
        p = config.ROOT / p
    if not p.exists():
        LOG.warn("form_sheet.csv_missing", path=str(p))
        return []
    with p.open(encoding="utf-8-sig", newline="") as fh:
        return _rows_from_values(list(csv.reader(fh)))


def load_rows() -> list[dict]:
    """All form responses as dicts (plus `_submitted`); [] when no source is configured."""
    rows = _from_api()
    if rows is not None:
        LOG.info("form_sheet.api", rows=len(rows))
        return rows
    csv_path = config.env("FORM_SHEET_CSV")
    if csv_path:
        rows = _from_csv(csv_path)
        LOG.info("form_sheet.csv", rows=len(rows))
        return rows
    LOG.warn("form_sheet.unconfigured")
    return []
