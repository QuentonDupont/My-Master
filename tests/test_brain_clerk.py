"""Folder-first clerk (8 Dec 2026): paused flows and the brain flow."""
from __future__ import annotations

import pathlib
import tempfile
import unittest

from core import brain, config, scheduler
from core.flow import Context, Every, Flow, agent
from flows.brain import BRAIN_FLOW
from tests.helpers import fixture_boards, sandbox


def _issue(key, summary="Something broke", status="To Do"):
    return {"key": key, "fields": {"summary": summary, "status": {"name": status},
                                   "priority": {"name": "High"}, "labels": ["tech_ops"],
                                   "created": "2026-12-08T09:00:00.000+0700"}}


class FakeReader:
    def __init__(self, new=(), statuses=None):
        self.new, self.statuses, self.queries = list(new), statuses or {}, []

    def search(self, jql, fields=None, **_kw):
        self.queries.append(jql)
        if "key in" in jql:
            return [{"key": k, "fields": {"status": {"name": s}}} for k, s in self.statuses.items()
                    if k in jql]
        return self.new


README = """---
type: "task"
key: "{key}"
area: "pesd1"
title: "t"
status: "waiting-dev"
waiting_on: "dev"
prdt: "{prdt}"
prdt_status: "To Do"
jira_status: "To Do"
updated: "2026-12-01"
---
# body stays untouched
"""


class BrainTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self._tmp.name)
        self._saved = config.BRAIN_DIR
        config.BRAIN_DIR = self.root

    def tearDown(self):
        config.BRAIN_DIR = self._saved
        self._tmp.cleanup()

    def _task(self, key, prdt=""):
        d = self.root / "work" / "pesd1" / key
        d.mkdir(parents=True)
        (d / "README.md").write_text(README.format(key=key, prdt=prdt))
        return d / "README.md"

    def test_new_ticket_goes_to_inbox_once_and_crashlytics_never(self):
        self._task("PESD1-1")
        reader = FakeReader(new=[_issue("PESD1-1"), _issue("PESD1-2"),
                                 _issue("PESD1-3", "[Crashlytics] [New Fatal Issue] x")])
        with sandbox(), fixture_boards():
            BRAIN_FLOW.run(Context("brain", execute=True, data={"reader": reader}))
            self.assertEqual(sorted(p.name for p in (self.root / "00-inbox").glob("*.md")),
                             ["PESD1-2.md"])
            text = (self.root / "00-inbox" / "PESD1-2.md").read_text()
            self.assertIn('key: "PESD1-2"', text)
            # second run: the inbox file now counts as known, nothing new is written
            ctx = Context("brain", execute=True, data={"reader": reader})
            BRAIN_FLOW.run(ctx)
            self.assertEqual(ctx["inbox_written"], [])

    def test_statuses_refreshed_and_closed_ticket_marked_done(self):
        readme = self._task("PESD1-10", prdt="PRDT-20")
        reader = FakeReader(statuses={"PESD1-10": "Live", "PRDT-20": "Live"})
        with sandbox(), fixture_boards():
            BRAIN_FLOW.run(Context("brain", execute=True, data={"reader": reader}))
        fm = brain.read_frontmatter(readme)
        self.assertEqual((fm["jira_status"], fm["prdt_status"], fm["status"], fm["waiting_on"]),
                         ("Live", "Live", "done", ""))
        self.assertIn("# body stays untouched", readme.read_text())

    def test_dry_run_writes_nothing(self):
        readme = self._task("PESD1-10", prdt="PRDT-20")
        before = readme.read_text()
        reader = FakeReader(new=[_issue("PESD1-9")], statuses={"PESD1-10": "Live"})
        with sandbox(), fixture_boards():
            ctx = Context("brain", execute=False, data={"reader": reader})
            BRAIN_FLOW.run(ctx)
        self.assertEqual(readme.read_text(), before)
        self.assertFalse((self.root / "00-inbox").exists())
        self.assertEqual(ctx["inbox_written"], ["PESD1-9"])
        self.assertEqual(ctx["tasks_updated"], ["PESD1-10"])

    def test_queries_stay_on_allowed_projects(self):
        self._task("PESD1-10", prdt="PRDT-20")
        reader = FakeReader(statuses={"PESD1-10": "To Do"})
        with sandbox(), fixture_boards():
            BRAIN_FLOW.run(Context("brain", execute=False, data={"reader": reader}))
        self.assertTrue(all("project" in q for q in reader.queries))


@agent("noop")
def _noop(ctx):
    """does nothing"""


class PausedFlowTests(unittest.TestCase):
    def test_paused_flow_is_not_ticked(self):
        with sandbox():
            reg = {"a": Flow("a", [_noop], triggers=[Every(60)]),
                   "b": Flow("b", [_noop], triggers=[Every(60)])}
            launched = []
            scheduler.tick(reg, launcher=lambda f, t: launched.append(f.name), paused={"b"})
            self.assertEqual(launched, ["a"])

    def test_config_pauses_the_agreed_flows_only(self):
        paused = scheduler.paused_flows()
        self.assertEqual(paused, {"research", "decisions", "content", "confluence", "rules",
                                  "daily-report"})
        for keep in ("intake", "mirror", "brain", "corpus", "housekeeping"):
            self.assertNotIn(keep, paused)


class TidyTests(unittest.TestCase):
    """18 Dec 2026: the clerk archives finished folders and handled inbox files."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self._tmp.name)
        self._saved = config.BRAIN_DIR
        config.BRAIN_DIR = self.root

    def tearDown(self):
        config.BRAIN_DIR = self._saved
        self._tmp.cleanup()

    def _task(self, key, status, jira, updated):
        d = self.root / "work" / "pesd1" / key
        d.mkdir(parents=True)
        (d / "README.md").write_text(README.format(key=key, prdt="")
                                     .replace('status: "waiting-dev"', f'status: "{status}"')
                                     .replace('jira_status: "To Do"', f'jira_status: "{jira}"')
                                     .replace('updated: "2026-12-01"', f'updated: "{updated}"'))
        return d

    def _inbox(self, key):
        d = self.root / "00-inbox"
        d.mkdir(exist_ok=True)
        (d / f"{key}.md").write_text('---\ntype: "inbox"\n---\n')
        return d / f"{key}.md"

    def _run(self, reader, execute=True):
        ctx = Context("brain", execute=execute, data={"reader": reader})
        with sandbox(), fixture_boards():
            BRAIN_FLOW.run(ctx)
        return ctx

    def test_done_closed_and_old_folder_is_archived(self):
        today = __import__("datetime").date.today().isoformat()
        old = self._task("PESD1-1", "done", "Live", "2026-11-01")
        recent = self._task("PESD1-2", "done", "Live", today)
        still_open = self._task("PESD1-3", "waiting-dev", "To Do", "2026-11-01")
        ctx = self._run(FakeReader(statuses={"PESD1-1": "Live", "PESD1-2": "Live", "PESD1-3": "To Do"}))
        self.assertEqual(ctx["archived"], ["PESD1-1"])
        self.assertFalse(old.exists())
        self.assertTrue(any((self.root / "archive").glob("*/work/pesd1/PESD1-1/README.md")))
        self.assertTrue(recent.exists() and still_open.exists())

    def test_archive_never_overwrites(self):
        self._task("PESD1-1", "done", "Live", "2026-11-01")
        month = __import__("datetime").date.today().strftime("%Y-%m")
        (self.root / "archive" / month / "work" / "pesd1" / "PESD1-1").mkdir(parents=True)
        ctx = self._run(FakeReader(statuses={"PESD1-1": "Live"}))
        self.assertEqual(ctx["archived"], [])
        self.assertTrue((self.root / "work" / "pesd1" / "PESD1-1").exists())

    def test_handled_inbox_files_are_cleared(self):
        self._task("PESD1-5", "waiting-dev", "To Do", "2026-12-01")
        has_folder, closed, waiting = self._inbox("PESD1-5"), self._inbox("PESD1-6"), self._inbox("PESD1-7")
        ctx = self._run(FakeReader(statuses={"PESD1-5": "To Do", "PESD1-6": "Live",
                                             "PESD1-7": "Waiting Support"}))
        self.assertEqual(sorted(ctx["inbox_cleared"]), ["PESD1-5", "PESD1-6"])
        self.assertFalse(has_folder.exists() or closed.exists())
        self.assertTrue(waiting.exists())
        self.assertIn("PESD1-6", brain.known_keys())  # archived inbox file is still known

    def test_dry_run_moves_nothing(self):
        folder = self._task("PESD1-1", "done", "Live", "2026-11-01")
        inbox = self._inbox("PESD1-6")
        ctx = self._run(FakeReader(statuses={"PESD1-1": "Live", "PESD1-6": "Live"}), execute=False)
        self.assertEqual((ctx["archived"], ctx["inbox_cleared"]), (["PESD1-1"], ["PESD1-6"]))
        self.assertTrue(folder.exists() and inbox.exists())


if __name__ == "__main__":
    unittest.main()
