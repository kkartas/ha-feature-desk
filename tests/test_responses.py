"""Regression checks for structured Codex replies. No account or network required."""

import json
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from agent import PLAN, REVIEW, Codex, validate
from desk import Desk
from home import Problem
from test_desk import OWNER, USER, FakeHome


def advisory(**extra):
    plan = {
        "kind": "advisory",
        "sensor": "",
        "light": "",
        "brightness": 0,
        "minutes": 0,
        "start": "",
        "end": "",
        "summary": "Review the existing light controller. " * 90,
        "requester_summary": "The owner is reviewing your idea.",
        "dashboard": "",
        "view": "",
        "changes": [],
    }
    return plan | extra


def reply(data):
    return subprocess.CompletedProcess(["codex"], 0, json.dumps(data).encode(), b"")


class ResponseTests(unittest.TestCase):
    def test_long_narratives_and_bounds(self):
        for fields, key, obj, limit in [
            (PLAN, "summary", advisory(), 12000),
            (
                REVIEW,
                "reason",
                {"accepted": False, "revision_requested": False, "findings": []},
                8000,
            ),
        ]:
            for n in (1200, 1201, limit):
                value = "β" * n
                self.assertEqual(
                    validate(dict(obj, **{key: value}), fields)[key], value
                )
            with self.assertRaisesRegex(Problem, rf"{key}.*{limit + 1}.*{limit}"):
                validate(dict(obj, **{key: "x" * (limit + 1)}), fields)

    def test_fields_remain_strict_and_errors_do_not_echo_data(self):
        for obj, fields, pattern in [
            (advisory(light="x" * 1201), PLAN, "light.*1201.*1200"),
            (advisory(brightness=True), PLAN, "brightness.*integer"),
            (advisory(kind="private-value"), PLAN, "kind"),
            (advisory(summary=None), PLAN, "summary.*string"),
            (
                advisory(changes=[{"path": "private-value", "value": 1}]),
                PLAN,
                r"changes\[0\].value.*string",
            ),
            (advisory(changes=[{}] * 9), PLAN, "changes.*9.*8"),
            (advisory(changes={}), PLAN, "changes.*array"),
            (advisory(**{"private-value": 1}), PLAN, "unexpected"),
            (
                {
                    "accepted": "private-value",
                    "reason": "test",
                    "revision_requested": False,
                    "findings": [],
                },
                REVIEW,
                "accepted.*boolean",
            ),
            ({"accepted": False}, REVIEW, "reason"),
        ]:
            with (
                self.subTest(pattern=pattern),
                self.assertRaisesRegex(Problem, pattern) as error,
            ):
                validate(obj, fields)
            self.assertNotIn("private-value", str(error.exception))

    def test_preview_retry_runs_both_steps_and_preserves_privacy(self):
        cli = Codex.__new__(Codex)
        cli.lock, cli.base, cli.opts = threading.Lock(), ["codex"], {}
        cli.status, cli.code, cli.check = "Connected", "", Mock(return_value=True)
        home = FakeHome()
        with tempfile.TemporaryDirectory() as root:
            desk = Desk(Path(root) / "test.db", OWNER, home, cli, False)
            try:
                desk.action(
                    USER,
                    {
                        "op": "new",
                        "title": "Review only",
                        "description": "Explain risks and tests.",
                    },
                )

                def run():
                    ticket = desk.rows()[0]
                    desk.action(
                        OWNER,
                        {
                            "op": "run",
                            "id": ticket["id"],
                            "revision": ticket["revision"],
                        },
                    )
                    desk.process()
                    return desk.rows()[0]

                plan = advisory()
                review = {
                    "accepted": True,
                    "reason": "Verified design only. " * 100,
                    "revision_requested": False,
                    "findings": [],
                }
                with patch(
                    "agent.subprocess.run",
                    side_effect=[
                        reply(advisory(summary="x" * 12001)),
                        reply(plan),
                        reply(review),
                    ],
                ) as execute:
                    first = run()
                    self.assertEqual(first["state"], "Paused")
                    self.assertIn("summary", first["history"][-1]["note"])
                    self.assertNotIn("summary", json.dumps(desk.view(USER)))
                    self.assertEqual(execute.call_count, 1)
                    result = run()
                    self.assertEqual(execute.call_count, 3)
                    self.assertIn(
                        plan["summary"], execute.call_args.kwargs["input"].decode()
                    )
                self.assertEqual(result["state"], "Design")
                self.assertEqual(result["review"], review)
                self.assertEqual(result["plan"], plan)
                self.assertNotIn("Verified design", json.dumps(desk.view(USER)))
                self.assertEqual(home.posts, [])
                self.assertFalse(desk.enabled)
            finally:
                desk.db.close()
