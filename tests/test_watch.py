import unittest
from unittest.mock import patch

import watch


def commit(sha="abc123", date="2026-12-29T03:00:00Z"):
    return {
        "sha": sha,
        "commit": {"committer": {"date": date}},
    }


class ReductionScanTests(unittest.TestCase):
    def setUp(self):
        self.state = {"since": "2026-12-29T02:00:00Z", "seen": []}

    @patch.object(watch, "save_state")
    @patch.object(watch, "req")
    @patch.object(watch, "load_state")
    def test_page_two_http_error_does_not_advance_cursor(self, load, req, save):
        load.return_value = (self.state.copy(), "old-state-sha")
        req.side_effect = [
            (200, [commit(f"sha-{i}") for i in range(100)]),
            (503, {"message": "temporary outage"}),
        ]

        result = watch.part2_new_reductions()

        self.assertEqual(result, 1)
        save.assert_not_called()

    @patch.object(watch, "save_state")
    @patch.object(watch, "req")
    @patch.object(watch, "load_state")
    def test_commit_detail_error_does_not_advance_cursor(self, load, req, save):
        load.return_value = (self.state.copy(), "old-state-sha")
        req.side_effect = [
            (200, [commit()]),
            (200, []),
            (502, {"message": "bad gateway"}),
        ]

        result = watch.part2_new_reductions()

        self.assertEqual(result, 1)
        save.assert_not_called()

    @patch.object(watch, "save_state")
    @patch.object(watch, "req")
    @patch.object(watch, "load_state")
    def test_file_read_error_does_not_advance_cursor(self, load, req, save):
        load.return_value = (self.state.copy(), "old-state-sha")
        detail = {
            "commit": {"message": "add reduction"},
            "files": [{"filename": "reductions/example.lean", "status": "modified"}],
        }
        req.side_effect = [
            (200, [commit()]),
            (200, []),
            (200, detail),
            (503, {"message": "temporary outage"}),
        ]

        result = watch.part2_new_reductions()

        self.assertEqual(result, 1)
        save.assert_not_called()

    @patch.object(watch, "save_state")
    @patch.object(watch, "issue")
    @patch.object(watch, "req")
    @patch.object(watch, "load_state")
    def test_failed_candidate_issue_keeps_pending_report(self, load, req, issue, save):
        load.return_value = (self.state.copy(), "old-state-sha")
        detail = {
            "commit": {"message": "add easy step"},
            "files": [{"filename": "reductions/example.lean", "status": "modified"}],
        }
        req.side_effect = [
            (200, [commit()]),
            (200, []),
            (200, detail),
            (200, "def H1 : Prop := True\n"),
        ]
        save.return_value = "pending-state-sha"
        issue.return_value = False

        result = watch.part2_new_reductions()

        self.assertEqual(result, 1)
        saved_state = save.call_args.args[0]
        self.assertIn("pending_report", saved_state)
        self.assertEqual(saved_state["since"], self.state["since"])
        self.assertEqual(saved_state["pending_report"]["new_shas"], ["abc123"])

    @patch.object(watch, "save_state")
    @patch.object(watch, "issue")
    @patch.object(watch, "load_state")
    def test_pending_report_failure_does_not_advance_cursor(self, load, issue, save):
        pending = {
            "title": "candidate report",
            "body": "candidate body",
            "next_since": "2026-12-29T03:00:00Z",
            "new_shas": ["abc123"],
        }
        state = dict(self.state, pending_report=pending)
        load.return_value = (state, "state-sha")
        issue.return_value = False

        result = watch.part2_new_reductions()

        self.assertEqual(result, 1)
        save.assert_not_called()

    @patch.object(watch, "save_state")
    @patch.object(watch, "req")
    @patch.object(watch, "load_state")
    def test_empty_scan_saves_state_only_after_complete_scan(self, load, req, save):
        load.return_value = (self.state.copy(), "old-state-sha")
        req.return_value = (200, [])
        save.return_value = "new-state-sha"

        result = watch.part2_new_reductions()

        self.assertEqual(result, 0)
        saved_state, saved_sha = save.call_args.args
        self.assertEqual(saved_sha, "old-state-sha")
        self.assertEqual(saved_state["since"], self.state["since"])

    @patch.object(watch, "save_state")
    @patch.object(watch, "issue")
    @patch.object(watch, "req")
    @patch.object(watch, "load_state")
    def test_successful_report_finalizes_using_new_blob_sha(self, load, req, issue, save):
        load.return_value = (self.state.copy(), "old-state-sha")
        detail = {
            "commit": {"message": "add easy step"},
            "files": [{"filename": "reductions/example.lean", "status": "modified"}],
        }
        req.side_effect = [
            (200, [commit()]),
            (200, []),
            (200, detail),
            (200, "def H1 : Prop := True\n"),
        ]
        issue.return_value = True
        save.side_effect = ["pending-state-sha", "final-state-sha"]

        result = watch.part2_new_reductions()

        self.assertEqual(result, 0)
        self.assertEqual(save.call_count, 2)
        final_state, final_sha = save.call_args.args
        self.assertEqual(final_sha, "pending-state-sha")
        self.assertNotIn("pending_report", final_state)
        self.assertEqual(final_state["since"], "2026-12-29T03:00:00Z")
        self.assertEqual(final_state["seen"], ["abc123"])


if __name__ == "__main__":
    unittest.main()
