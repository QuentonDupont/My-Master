"""requester-email flow: fill PESD1 Requester Email from the issue-reporting form (18 Dec 2026)."""
import datetime as dt
import unittest

from core import flow as flow_mod, form_sheet, requester
from flows import requester_email as rf

FIELD = "customfield_10304"


def row(ts, title, email, desc=""):
    return {"Timestamp": ts, "Title": title, "Description": desc, "Email Address": email,
            "_submitted": form_sheet.parse_timestamp(ts)}


def issue(key, summary, created, value=None, desc=""):
    return {"key": key, "fields": {"summary": summary, "description": desc,
                                   "created": created, FIELD: value}}


ROWS = [
    row("12/15/2026 17:14:31", "reverse status for shipment 17782 on henry to be in transit",
        "kanyasorn.khum@pomelofashion.com"),
    row("11/04/2026 11:34:24", "33943-55621 the currency is wrong, could you fix",
        "buyer@pomelofashion.com", desc="PO 33943 invoice 55621 currency USD should be THB"),
]


class MatchFormTest(unittest.TestCase):
    def test_same_title_within_window_is_high(self):
        m = requester.match_form(issue("PESD1-11478", "reverse status for shipment 17782 on henry to be in transit",
                                       "2026-12-15T17:14:40.000+0700"), ROWS)
        self.assertEqual((m.confidence, m.email), ("high", "kanyasorn.khum@pomelofashion.com"))

    def test_same_title_outside_window_is_unknown(self):
        m = requester.match_form(issue("PESD1-1", "reverse status for shipment 17782 on henry to be in transit",
                                       "2026-12-15T18:30:00.000+0700"), ROWS)
        self.assertEqual(m.confidence, "unknown")

    def test_edited_title_with_similar_description_is_medium_only(self):
        m = requester.match_form(issue("PESD1-11382", "Below PO currency are wrong",
                                       "2026-11-04T11:35:00.000+0700",
                                       desc="PO 33943 invoice 55621 currency USD should be THB"), ROWS)
        self.assertEqual((m.confidence, m.email), ("medium", "buyer@pomelofashion.com"))

    def test_two_emails_for_the_same_title_is_ambiguous(self):
        rows = ROWS + [row("12/15/2026 17:15:00", "reverse status for shipment 17782 on henry to be in transit",
                           "someone.else@pomelofashion.com")]
        m = requester.match_form(issue("PESD1-11478", "reverse status for shipment 17782 on henry to be in transit",
                                       "2026-12-15T17:14:40.000+0700"), rows)
        self.assertIn("requester_ambiguous", m.flags)


class FakeReader:
    def __init__(self, issues):
        self.issues = issues

    def search(self, jql, fields=None):
        return self.issues


class FakeWriter:
    def __init__(self):
        self.calls = []

    def set_requester_email(self, key, field_id, value):
        self.calls.append((key, field_id, value))


def run(issues, execute):
    writer = FakeWriter()
    ctx = flow_mod.Context("requester-email", execute=execute,
                           data={"form_rows": ROWS, "reader": FakeReader(issues), "writer": writer})
    rf.REQUESTER_EMAIL.run(ctx)
    return ctx, writer


class FlowTest(unittest.TestCase):
    ISSUES = [
        issue("PESD1-11478", "reverse status for shipment 17782 on henry to be in transit",
              "2026-12-15T17:14:40.000+0700"),
        issue("PESD1-11382", "Below PO currency are wrong", "2026-11-04T11:35:00.000+0700",
              desc="PO 33943 invoice 55621 currency USD should be THB"),
        issue("PESD1-9", "reverse status for shipment 17782 on henry to be in transit",
              "2026-12-15T17:14:40.000+0700", value="already@pomelofashion.com"),
        issue("PESD1-8", "[Crashlytics] crash", "2026-12-15T17:14:40.000+0700"),
    ]

    def test_writes_only_high_matches_into_empty_fields(self):
        ctx, writer = run(self.ISSUES, execute=True)
        self.assertEqual(writer.calls, [("PESD1-11478", FIELD, "kanyasorn.khum@pomelofashion.com")])
        self.assertEqual([r["ticket"] for r in ctx["report"]["review"]], ["PESD1-11382"])

    def test_dry_run_writes_nothing(self):
        ctx, writer = run(self.ISSUES, execute=False)
        self.assertEqual(writer.calls, [])
        self.assertEqual(ctx["report"]["would_write"], ["PESD1-11478"])

    def test_no_sheet_stops_without_writing(self):
        writer = FakeWriter()
        ctx = flow_mod.Context("requester-email", execute=True,
                               data={"form_rows": [], "reader": FakeReader(self.ISSUES), "writer": writer})
        rf.REQUESTER_EMAIL.run(ctx)
        self.assertEqual(writer.calls, [])
        self.assertIn("error", ctx["report"])


class SanctionTest(unittest.TestCase):
    def test_writer_is_sanctioned_and_unattended(self):
        self.assertIn("write_requester_email", flow_mod.SANCTIONED_JIRA_WRITERS)
        self.assertIn("write_requester_email", flow_mod.UNATTENDED_JIRA_WRITERS)


class SheetParseTest(unittest.TestCase):
    def test_rows_from_values_parses_form_timestamps(self):
        rows = form_sheet._rows_from_values([["Timestamp", "Title", "Email Address"],
                                             ["12/18/2026 12:28:31", "Please correct TTB order", "a@b.com"],
                                             ["", "no timestamp", "x@y.com"]])
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["_submitted"], dt.datetime(2026, 12, 18, 12, 28, 31))


if __name__ == "__main__":
    unittest.main()
