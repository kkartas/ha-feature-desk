import json
import tempfile
import unittest
from email.message import Message
from pathlib import Path
from unittest.mock import Mock, patch

from agent import PLAN, REVIEW, device_code, schema, validate
from desk import Desk
from home import Home, Problem, compile_plan
from server import identity

OWNER, USER, OTHER = "a" * 32, "b" * 32, "c" * 32
PHONE = "notify.mobile_app_guest"
SENSOR, LIGHT, DOOR = (
    "binary_sensor.hall_motion",
    "light.hall",
    "binary_sensor.front_door",
)
PLAN_LIGHT = {
    "kind": "motion_light",
    "sensor": SENSOR,
    "light": LIGHT,
    "minutes": 0,
    "brightness": 30,
    "start": "22:00",
    "end": "05:00",
    "summary": "Turn on the hall light overnight.",
}
PLAN_DOOR = {
    "kind": "door_reminder",
    "sensor": DOOR,
    "light": "",
    "minutes": 5,
    "brightness": 0,
    "start": "",
    "end": "",
    "summary": "Door open alert.",
}


class FakeHome(Home):
    def __init__(self):
        super().__init__(
            "test",
            {
                "entities": [SENSOR, LIGHT, DOOR],
                "phones": [{"user_id": USER, "action": PHONE}],
            },
        )
        self.configs = {}
        self.posts = []
        self.state = "on"

    def scan(self):
        from knowledge import Snapshot

        objs = {
            s["entity_id"]: s
            for s in self.request("states")
            if s["entity_id"] != "automation.test"
        }
        return Snapshot(self, objs, {}, {})

    def request(self, path, body=None, missing=False, *, method=None):
        if method == "DELETE":
            return self.configs.pop(path.split("/")[-1])
        if path == "services":
            return [
                {"domain": "notify", "services": {"mobile_app_guest": {}, "notify": {}}}
            ]
        if path == "states":
            return [
                {
                    "entity_id": k,
                    "state": "off",
                    "attributes": {
                        "device_class": v,
                        "supported_color_modes": ["brightness"],
                    },
                }
                for k, v in [
                    (SENSOR, "motion"),
                    (LIGHT, "light"),
                    (DOOR, "door"),
                    ("light.outside", "light"),
                ]
            ] + [
                {
                    "entity_id": "automation.test",
                    "state": self.state,
                    "attributes": {"id": k},
                }
                for k in self.configs
            ]
        if body is not None:
            self.posts.append((path, body))
        if path.startswith("config/automation/config/"):
            key = path.split("/")[-1]
            if body is not None:
                self.configs[key] = dict(body, id=key)
            return self.configs.get(key)
        if path == "services/automation/turn_off":
            self.state = "off"
        elif path != "services/notify/mobile_app_guest":
            raise AssertionError(path)


class FakeAgent:
    status = "Connected"
    code = "FAKE-CODE"
    plan = PLAN_LIGHT
    accepted = True

    def __init__(self):
        self.calls = []

    def generate(self, context, review=False):
        self.calls.append(context)
        return (
            {"accepted": self.accepted, "reason": "Review result"}
            if review
            else self.plan
        )


class Workflow(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "desk.db"
        self.home = FakeHome()
        self.agent = FakeAgent()
        self.d = Desk(self.path, OWNER, self.home, self.agent, True)
        self.addCleanup(self.d.db.close)
        self.d.action(
            USER, {"op": "new", "title": "Hall light", "description": "Motion at night"}
        )

    def t(self):
        return self.d.rows()[0]

    def act(self, op, uid=OWNER, **kwargs):
        row = self.t()
        self.d.action(
            uid,
            dict(
                {
                    "op": op,
                    "id": row["id"],
                    "revision": row["revision"],
                    "key": row["key"],
                },
                **kwargs,
            ),
        )

    def propose(self):
        self.act("run")
        self.d.process()

    def test_end_to_end(self):
        self.assertEqual(self.agent.calls, [])
        self.propose()
        self.assertEqual(len(self.agent.calls), 2)
        self.assertEqual(self.home.posts, [])
        self.assertEqual(self.t()["state"], "Approval")
        self.assertEqual(self.t()["config"]["conditions"][0]["after"], "22:00:00")
        self.act("deploy")
        self.assertEqual(self.t()["state"], "Installed")
        self.assertEqual(self.home.posts[-1][0], "services/notify/mobile_app_guest")
        with self.assertRaises(Problem):
            self.act("confirm", OWNER)
        self.act("confirm", USER)
        self.assertEqual(self.t()["state"], "Done")
        self.act("disable")
        self.assertEqual(self.t()["state"], "Disabled")
        self.assertEqual(self.home.state, "off")

    def test_ingress(self):
        headers = Message()
        with self.assertRaises(Problem):
            identity("172.30.32.2", headers)
        headers["X-Remote-User-Id"] = USER
        self.assertEqual(identity("172.30.32.2", headers), USER)
        with self.assertRaises(Problem):
            identity("127.0.0.1", headers)
        headers["X-Remote-User-Id"] = OWNER
        with self.assertRaises(Problem):
            identity("172.30.32.2", headers)

    def test_authorization_and_stale_version(self):
        self.assertEqual(self.d.view(OTHER)["tickets"], [])
        for op in ("login", "logout", "run", "deploy", "close", "disable", "ask"):
            with self.assertRaises(Problem):
                self.act(op, USER)
        self.propose()
        for op in ("deploy", "run"):
            with self.assertRaises(Problem):
                self.act(op, revision=1)
        self.assertNotIn("config", self.d.view(USER)["tickets"][0])
        self.assertNotIn("code", self.d.view(USER))
        with self.assertRaises(Problem):
            self.act("deploy", key="fake")
        self.d.enabled = False
        with self.assertRaises(Problem):
            self.act("deploy")
        self.assertEqual(self.home.posts, [])

    def test_clarify_and_manual(self):
        self.agent.plan = dict(PLAN_LIGHT, kind="clarify", summary="Which room?")
        self.propose()
        self.assertEqual(self.t()["state"], "Manual")
        self.act("ask", note="Which room?")
        with self.assertRaises(Problem):
            self.act("reply", OTHER, note="kitchen")
        self.act("reply", USER, note="Hall")
        self.agent.plan = dict(PLAN_LIGHT, kind="unsupported")
        self.propose()
        self.assertIn("Hall", self.agent.calls[-1]["discussion"])
        self.assertEqual(self.t()["state"], "Manual")

    def test_door(self):
        self.agent.plan = PLAN_DOOR
        self.propose()
        self.assertNotIn(PHONE, json.dumps(self.agent.calls))
        self.assertEqual(
            self.t()["config"]["triggers"][0]["options"]["for"], "00:05:00"
        )
        self.act("deploy")
        self.assertEqual(self.home.posts[0][1]["actions"][0]["action"], PHONE)

    def test_reject(self):
        self.agent.accepted = False
        self.propose()
        self.assertEqual(self.t()["state"], "Review failed")
        with self.assertRaises(Problem):
            self.act("deploy")

    def test_owner_discovery(self):
        info = self.home.discover()
        self.assertIn("light.outside", info["devices"])
        self.assertEqual(info["actions"], [PHONE])
        self.assertNotIn("light.outside", self.home.inventory())

    def test_inventory_and_changes(self):
        self.propose()
        self.assertNotIn("light.outside", self.agent.calls[0]["devices"])
        self.home.entities.remove(LIGHT)
        self.act("deploy")
        self.assertEqual(self.t()["state"], "Recheck")
        self.assertEqual(self.home.posts, [])

    def test_collision_and_drift(self):
        self.propose()
        self.home.configs[self.t()["key"]] = {"alias": "someone else"}
        self.act("deploy")
        self.assertEqual(self.t()["state"], "Inspect")
        self.act("check")
        self.act("disable")
        self.assertEqual(self.home.posts, [])

    def test_crash_recovery(self):
        self.act("run")
        other = Desk(self.path, OWNER, self.home, self.agent)
        self.addCleanup(other.db.close)
        self.assertEqual(self.t()["state"], "Paused")
        self.propose()
        self.d.save(self.t(), "Deploying")
        after = Desk(self.path, OWNER, self.home, self.agent)
        self.addCleanup(after.db.close)
        self.assertEqual(self.t()["state"], "Inspect")
        with self.assertRaises(Problem):
            self.act("deploy")

    def test_no_blind_retries(self):
        self.agent.generate = Mock(side_effect=Problem("Usage limit reached"))
        self.propose()
        self.d.process()
        self.assertEqual(self.agent.generate.call_count, 1)
        self.assertEqual(self.t()["state"], "Paused")

    def test_unknown_post_result(self):
        self.home.remove_created = Mock(side_effect=Problem("Connection lost"))
        self.propose()
        with patch.object(self.home, "verify", side_effect=Problem("timeout")):
            self.act("deploy")
        self.assertEqual(self.t()["state"], "Inspect")
        self.act("check")
        self.assertEqual(self.t()["state"], "Installed")
        self.assertEqual(
            len([p for p, b in self.home.posts if p.startswith("config/")]), 1
        )

    def test_reject_invalid_plans(self):
        for k, v in [
            ("sensor", "binary_sensor.unknown"),
            ("light", "light.outside"),
            ("brightness", 101),
            ("start", "25:01"),
            ("end", ""),
            ("kind", "unlock"),
            ("brightness", True),
            ("minutes", 1),
        ]:
            with self.assertRaises(Problem):
                compile_plan(
                    self.t(), dict(PLAN_LIGHT, **{k: v}), self.home.inventory(), PHONE
                )
        with self.assertRaises(Problem):
            compile_plan(self.t(), PLAN_DOOR, self.home.inventory(), None)
        with self.assertRaises(Problem):
            validate({"accepted": 1, "reason": "yes"}, REVIEW)
        with self.assertRaises(Problem):
            validate(dict(PLAN_LIGHT, action="unlock"), PLAN)
        with self.assertRaises(Problem):
            Home("", {"phones": [{"user_id": USER, "action": "notify.notify"}]})

    def test_cli_schemas(self):
        for n, s in [("plan", PLAN), ("review", REVIEW)]:
            self.assertEqual(
                json.loads(
                    (
                        Path(__file__).parents[1] / "feature_desk" / (n + ".json")
                    ).read_text()
                ),
                schema(s),
            )
        self.assertEqual(device_code("\x1b[33mABCD-12345\x1b[0m"), "ABCD-12345")
        self.assertEqual(device_code("never share this code"), "")


if __name__ == "__main__":
    unittest.main()
