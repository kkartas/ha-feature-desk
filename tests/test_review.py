"""Owner-only analysis, bounded revision and design decisions."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from agent import PLAN, REVIEW, RULES, validate
from desk import Desk
from home import Home, Problem
from test_desk import LIGHT, OTHER, OWNER, PLAN_LIGHT, SENSOR, USER, FakeAgent, FakeHome
from test_responses import advisory
from test_v2 import House

DRAFT = (
    "We can adjust the existing lighting schedule after the owner checks the settings."
)
REPORT = advisory(
    summary=f"Check light.outside and preserve the existing automation.test before using {SENSOR}.",
    requester_summary=DRAFT,
)
PASS = {
    "accepted": True,
    "reason": "The private assessment is consistent.",
    "findings": [
        {"severity": "warning", "message": "Verify the device first."},
        {"severity": "recommendation", "message": "Test the timing."},
    ],
    "revision_requested": False,
}
FAIL = {
    "accepted": False,
    "reason": "Private feedback about the proposed scope.",
    "findings": [{"severity": "blocking", "message": "Missing test cases."}],
    "revision_requested": True,
}


class ReviewFlow(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "test.db"
        self.home = FakeHome()
        self.home.phones = {}
        self.home.excluded = {SENSOR}
        self.agent = FakeAgent()
        self.d = Desk(self.path, OWNER, self.home, self.agent, False)
        self.addCleanup(self.d.db.close)
        self.d.action(
            USER,
            {"op": "new", "title": "Lighting review", "description": "Design only"},
        )

    def ticket(self):
        return self.d.view(OWNER)["tickets"][0]

    def action(self, op, uid=OWNER, **extra):
        t = self.ticket()
        self.d.action(
            uid,
            {
                "id": t["id"],
                "revision": t["revision"],
                "key": t["key"],
                "op": op,
                **extra,
            },
        )

    def run_job(self, *replies):
        self.agent.generate = Mock(side_effect=replies)
        self.action("run")
        self.d.process()
        return self.ticket()

    def test_owner_audience_and_permissions(self):
        t = self.run_job(REPORT, PASS)
        self.assertIn("private to the OWNER", RULES)
        self.assertEqual(t["state"], "Design")
        ctx = self.agent.generate.call_args.args[0]
        self.assertEqual(ctx["scope"], "design only")
        self.assertEqual(ctx["audience"]["summary"], "owner only")
        self.assertEqual(ctx["owner_assessment"], REPORT["summary"])
        self.assertEqual(ctx["requester_summary"], DRAFT)
        self.assertEqual(
            {i["entity"] for i in t["permissions"]}, {SENSOR, "light.outside"}
        )
        self.assertNotIn("light.outside", self.home.entities)
        self.assertIn(SENSOR, self.home.excluded)
        self.assertFalse(self.home.editable)
        self.assertEqual(
            [f["severity"] for f in t["findings"]], ["warning", "recommendation"]
        )
        self.assertEqual(t["diagnostics"]["outcome"], "Design")
        self.assertEqual(self.d.view(OTHER)["tickets"], [])
        private = json.dumps(self.d.view(USER))
        for value in (
            DRAFT,
            "light.outside",
            SENSOR,
            "private assessment",
            "diagnostics",
            "permissions",
            "test the timing",
        ):
            self.assertNotIn(value, private)
        self.action("analyze")
        self.assertEqual(self.ticket()["analysis"]["permissions"], t["permissions"])

    def test_explicit_summary_sharing_and_replacement(self):
        t = self.run_job(REPORT, PASS)
        for uid in (USER, OTHER):
            with self.assertRaises(Problem):
                self.action("share", uid, note="test")
        with self.assertRaises(Problem):
            self.action("share", key="old", note="test")
        with self.assertRaises(Problem):
            self.action("share", note="x" * 501)
        self.action("share", note="We are reviewing your suggestion.")
        request = self.d.view(USER)["tickets"][0]
        self.assertEqual(request["shared_summary"], "We are reviewing your suggestion.")
        self.assertNotIn(DRAFT, json.dumps(request))
        with self.assertRaises(Problem):
            self.action("share", revision=t["revision"], note="stale")
        self.action("run")
        self.assertNotIn("shared_summary", self.d.view(USER)["tickets"][0])

    def test_design_approval_never_becomes_installation(self):
        self.d.enabled = True
        self.run_job(REPORT, PASS)
        for op, uid in [
            ("approve_design", USER),
            ("approve", OWNER),
            ("deploy", OWNER),
        ]:
            with self.assertRaises(Problem):
                self.action(op, uid)
        self.action("approve_design")
        self.assertEqual(self.ticket()["state"], "Design approved")
        for op in ("deploy", "approve", "undo", "approve_design", "disable"):
            with self.assertRaises(Problem):
                self.action(op)
        self.assertEqual(self.home.posts, [])

    def test_design_drift_and_missing_scan_block(self):
        self.run_job(REPORT, PASS)
        self.home.entities.remove(LIGHT)
        self.action("approve_design")
        self.assertEqual(self.ticket()["state"], "Recheck")
        self.d.home = House()
        self.d.home.gaps = ["demo missing board"]
        self.assertEqual(self.run_job(REPORT, PASS)["state"], "Conflict")
        with self.assertRaises(Problem):
            self.action("approve_design")

    def test_correction_includes_feedback_and_private_history(self):
        self.home.scan = Mock(wraps=self.home.scan)
        t = self.run_job(REPORT, FAIL, dict(REPORT, summary="Corrected design"), PASS)
        self.assertEqual(self.agent.generate.call_count, 4)
        self.assertEqual(self.home.scan.call_count, 2)
        calls = self.agent.generate.call_args_list
        self.assertEqual(calls[2].args[0]["revision_feedback"]["review"], FAIL)
        self.assertNotIn("revision_feedback", calls[3].args[0])
        self.assertEqual(self.d.usage(), 2)
        self.assertEqual(t["state"], "Design")
        self.assertEqual(t["diagnostics"]["attempt"], 2)
        self.assertEqual(t["versions"][0]["review"], FAIL)
        self.assertNotIn("Private feedback", json.dumps(self.d.view(USER)))
        self.assertFalse(self.home.posts)

    def test_limits_and_no_implicit_retry(self):
        self.home.revision_limit = 0
        self.assertIn("limit", self.run_job(REPORT, FAIL)["diagnostics"]["stop"])
        self.home.revision_limit = 2
        self.home.limit = 2
        self.assertIn("Daily", self.run_job(REPORT, FAIL)["diagnostics"]["stop"])
        self.assertEqual(self.agent.generate.call_count, 2)
        self.home.limit = 8
        self.run_job(REPORT, dict(FAIL, revision_requested=False))
        self.assertEqual(self.agent.generate.call_count, 2)
        t = self.run_job(*([REPORT, FAIL] * 3))
        self.assertEqual(t["state"], "Review failed")
        self.assertEqual(self.agent.generate.call_count, 6)
        self.assertEqual(t["diagnostics"]["attempt"], 3)
        self.assertFalse(self.home.posts)

    def test_no_scope_increase_or_retry_after_error(self):
        t = self.run_job(REPORT, FAIL, PLAN_LIGHT)
        self.assertEqual(t["state"], "Paused")
        self.assertIn("target", t["diagnostics"]["error"])
        self.assertNotIn("config", t)
        self.assertEqual(self.agent.generate.call_count, 3)
        self.assertFalse(self.home.posts)
        t = self.run_job(Problem("Invalid Codex field plan.summary."))
        self.assertEqual(t["state"], "Paused")
        self.assertEqual(t["diagnostics"]["stage"], "Codex proposal")
        self.assertEqual(self.agent.generate.call_count, 1)
        self.assertNotIn("plan.summary", json.dumps(self.d.view(USER)))

    def test_local_conflict_and_reviewer_block_take_priority(self):
        t = self.run_job(PLAN_LIGHT, FAIL)
        self.assertEqual(t["state"], "Conflict")
        self.assertEqual(self.agent.generate.call_count, 2)
        self.assertIn("safety", t["diagnostics"]["stop"])
        t = self.run_job(REPORT, dict(FAIL, accepted=True, revision_requested=False))
        self.assertEqual(t["state"], "Review failed")
        with self.assertRaises(Problem):
            self.action("approve_design")
        with self.assertRaises(Problem):
            self.action("share", note="private")

    def test_strict_schema_and_option_limits(self):
        validate(PASS, REVIEW)
        validate(REPORT, PLAN)
        for bad in (True, -1, 3, "1"):
            with self.assertRaises(Problem):
                Home("", {"revision_limit": bad})
        for bad in (
            dict(PASS, findings=[{"severity": "ok", "message": "bad"}]),
            dict(PASS, findings=[PASS["findings"][0]] * 13),
            dict(PASS, revision_requested=1),
        ):
            with self.assertRaises(Problem):
                validate(bad, REVIEW)
        with self.assertRaises(Problem):
            validate(dict(REPORT, requester_summary="x" * 501), PLAN)
        t = self.run_job(dict(REPORT, light=LIGHT))
        self.assertEqual(t["state"], "Paused")
        self.assertNotIn("config", t)

    def test_existing_failed_ticket_is_preserved(self):
        self.run_job(REPORT, dict(FAIL, revision_requested=False))
        before = self.d.rows()[0]
        again = Desk(self.path, OWNER, self.home, self.agent, False)
        self.addCleanup(again.db.close)
        self.assertEqual(again.rows()[0], before)
        self.assertEqual(self.agent.generate.call_count, 2)
