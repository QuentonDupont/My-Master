"""Our own comments must not make intake re-draft a ticket (18 Dec 2026).

The board owner's account is also the account My-Master and the Claude sessions post
with. When it comments (an internal RCA, a reply), the ticket's content hash changed
and intake drafted the ticket again although nothing new came from the requester
(PESD1-11465, PESD1-11479 re-drafted after being rejected on 16 Dec).
"""
import unittest
from unittest import mock

from agents.jira_leader import sources
from flows import intake

ME = "62aab557a80881006f6333bf"


def issue(*authors):
    return {"key": "PESD1-1", "fields": {
        "summary": "s", "description": "d",
        "comment": {"comments": [{"author": {"accountId": a}} for a in authors]}}}


class CommentCountTest(unittest.TestCase):
    def test_counts_every_comment_without_an_account_to_ignore(self):
        self.assertEqual(sources.comment_count(issue(ME, "requester")), 2)

    def test_ignores_comments_by_the_given_account(self):
        self.assertEqual(sources.comment_count(issue(ME, "requester", ME), ignore_account=ME), 1)


class HashOfTest(unittest.TestCase):
    def setUp(self):
        sources._own_account.cache_clear()

    def test_own_comment_does_not_change_the_hash(self):
        with mock.patch.dict("os.environ", {"JIRA_ACCOUNT_ID": ME}):
            sources._own_account.cache_clear()
            self.assertEqual(intake.hash_of(issue("requester")),
                             intake.hash_of(issue("requester", ME)))

    def test_requester_comment_still_changes_the_hash(self):
        with mock.patch.dict("os.environ", {"JIRA_ACCOUNT_ID": ME}):
            sources._own_account.cache_clear()
            self.assertNotEqual(intake.hash_of(issue(ME)),
                                intake.hash_of(issue(ME, "requester")))

    def test_unknown_own_account_counts_everything(self):
        with mock.patch.dict("os.environ", {"JIRA_ACCOUNT_ID": ""}), \
             mock.patch.object(sources, "JiraReadClient", side_effect=RuntimeError("offline")):
            sources._own_account.cache_clear()
            self.assertNotEqual(intake.hash_of(issue()), intake.hash_of(issue(ME)))


if __name__ == "__main__":
    unittest.main()
