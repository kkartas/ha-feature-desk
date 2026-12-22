import json
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import Mock, patch

from agent import PLAN, validate
from desk import Desk
from home import Problem, compile_plan
from knowledge import Snapshot
from scan import collect
from test_desk import (
    LIGHT,
    OTHER,
    OWNER,
    PHONE,
    PLAN_LIGHT,
    SENSOR,
    USER,
    FakeAgent,
    FakeHome,
)

AUTO = "automation.hall_motion"
SCRIPT = "script.hall_lighting"
BULB = "light.hall_bulb"
BASE = {
    "id": "controller",
    "triggers": [
        {
            "trigger": "occupancy.detected",
            "target": {"entity_id": "binary_sensor.demo_presence"},
        }
    ],
    "actions": [{"action": SCRIPT}],
    "conditions": [{"condition": "time", "after": "02:15:00", "before": "08:45:00"}],
}
RULE = {
    "sequence": [
        {
            "action": "light.turn_on",
            "target": {"entity_id": LIGHT},
            "data": {"brightness_pct": 20, "color_temp_kelvin": 3000},
        },
        {
            "action": "notify.mobile_app_guest",
            "data": {"message": "do not send this prose", "api_key": "do-not-copy"},
        },
    ]
}
EDIT = dict(
    PLAN_LIGHT,
    kind="edit",
    light="",
    sensor="",
    changes=[{"path": SCRIPT + "/sequence/0/data/brightness_pct", "value": "15"}],
)


class House(FakeHome):
    def __init__(self):
        super().__init__()
        self.rules = {
            AUTO: deepcopy(BASE),
            SCRIPT: deepcopy(RULE),
            "automation.hall_manual_hold": {"trigger": [{"entity_id": BULB}]},
        }
        self.ui = {
            "demo-guide": {
                "views": [
                    {
                        "title": "Lighting",
                        "cards": [
                            {
                                "type": "markdown",
                                "content": f"{SENSOR} was unreliable. Use binary_sensor.demo_presence. Reading mode requires confirmation.\nPassword: topsecret",
                            }
                        ],
                    }
                ]
            },
            "demo-tablet": {
                "views": [
                    {
                        "type": "sections",
                        "title": "Hall",
                        "sections": [
                            {
                                "cards": [
                                    {
                                        "type": "custom:mushroom-light-card",
                                        "entity": LIGHT,
                                        "tap_action": {"action": "toggle"},
                                    }
                                ]
                            }
                        ],
                    }
                ]
            },
        }
        self.editable = {AUTO, SCRIPT}
        self.owner = OWNER
        self.fail = False
        self.gaps = []

    def scan(self):
        states = {s["entity_id"]: s for s in super().request("states")}
        states[LIGHT]["attributes"]["entity_id"] = [BULB]
        states[AUTO] = {
            "entity_id": AUTO,
            "state": "on",
            "attributes": {"id": "controller"},
        }
        states[SCRIPT] = {"entity_id": SCRIPT, "state": "off", "attributes": {}}
        return Snapshot(self, states, self.rules, self.ui, gaps=self.gaps)

    def request(self, path, body=None, missing=False, *, method=None):
        for entity, url in [
            (SCRIPT, "config/script/config/hall_lighting"),
            (AUTO, "config/automation/config/controller"),
        ]:
            if path == url:
                if body is not None:
                    self.posts.append((path, deepcopy(body)))
                    self.rules[entity] = deepcopy(body)
                return deepcopy(self.rules[entity])
            if path == "states/" + entity:
                return {"state": "on" if entity == AUTO else "off"}
        if path == "services/notify/mobile_app_owner":
            self.posts.append((path, body))
            return []
        return super().request(path, body, missing, method=method)

    def loaded(self, entity):
        if self.fail:
            self.fail = False
            raise Problem("Readback failure")
        return deepcopy(self.rules[entity])


class Pilot(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "db"
        self.h = House()
        self.agent = FakeAgent()
        self.d = Desk(self.path, OWNER, self.h, self.agent, False)
        self.addCleanup(self.d.db.close)
        self.new()

    def new(self, uid=USER):
        self.d.action(
            uid,
            {
                "op": "new",
                "title": "Hall brightness",
                "description": "15 percent at night",
            },
        )

    def t(self):
        return self.d.view(OWNER)["tickets"][0]

    def act(self, op, uid=OWNER, **args):
        t = self.t()
        self.d.action(
            uid, dict(op=op, id=t["id"], revision=t["revision"], key=t["key"], **args)
        )

    def propose(self, plan=PLAN_LIGHT):
        self.agent.plan = plan
        self.act("run")
        self.d.process()
        return self.t()

    def test_controller_guide_ui_and_group(self):
        t = self.propose()
        self.assertEqual(t["state"], "Conflict")
        issues = " ".join(t["conflicts"])
        for term in (AUTO, SCRIPT, "manual", "Sensor warning"):
            self.assertIn(term, issues)
        self.assertEqual(len(self.agent.calls), 2)
        for ctx in self.agent.calls:
            payload = json.dumps(ctx)
            for term in (
                "occupancy.detected",
                "02:15:00",
                "3000",
                "Reading mode",
                "unreliable",
                "demo-tablet",
                "custom:mushroom-light-card",
                "tap_action",
            ):
                self.assertIn(term, payload)
            for term in ("topsecret", "do-not-copy", "do not send this prose", PHONE):
                self.assertNotIn(term, payload)
        with self.assertRaises(Problem):
            self.act("approve")
        self.assertNotIn("scan", self.d.view(USER)["tickets"][0])
        self.assertNotIn("Review result", json.dumps(self.d.view(USER)))

    def test_device_registry_and_location_actions(self):
        inv = self.h.scan().objects
        metadata = {
            "entity": [{"id": "registry_id", "entity_id": LIGHT, "device_id": "lamp"}],
            "device": [{"id": "lamp", "area_id": "hall"}],
            "area": [
                {
                    "area_id": "hall",
                    "name": "Hall",
                    "floor_id": "downstairs",
                    "labels": ["night"],
                }
            ],
        }
        for action in [
            {"type": "toggle", "domain": "light", "entity_id": "registry_id"},
            {"type": "turn_off", "domain": "light", "device_id": "lamp"},
            {"action": "light.turn_on", "target": {"area_id": "hall"}},
            {"action": "light.turn_on", "target": {"label_id": ["night"]}},
            {"action": "light.turn_on", "target": {"floor_id": "downstairs"}},
            {"action": "light.turn_on", "target": {"device_id": "lamp"}},
        ]:
            with self.subTest(action=action):
                scan = Snapshot(
                    self.h, inv, {AUTO: {"actions": [action]}}, {}, metadata
                )
                self.assertIn(AUTO, " ".join(scan.conflicts(PLAN_LIGHT)))
                self.assertIn(AUTO, scan.trace({LIGHT}))

    def test_indirect_scene_and_reply_focus(self):
        rules = {
            "scene.dinner": {"entities": {LIGHT: {"state": "on"}}},
            "automation.cooking": {
                "actions": [
                    {"action": "scene.turn_on", "target": {"entity_id": "scene.dinner"}}
                ]
            },
        }
        scan = Snapshot(self.h, self.h.scan().objects, rules, {})
        self.assertIn("automation.cooking", " ".join(scan.conflicts(PLAN_LIGHT)))
        ticket = {
            "title": "Front door",
            "description": "When open",
            "history": [{"state": "Submitted", "note": "Use the hall light"}],
        }
        self.assertIn("scene.dinner", scan.focus(ticket)["dependencies"])

    def test_recheck_legacy_without_codex(self):
        t = self.t()
        t["plan"] = PLAN_LIGHT
        self.d.save(t, "Approval", "old")
        app = Desk(self.path, OWNER, self.h, self.agent, False)
        self.addCleanup(app.db.close)
        self.d = app
        self.assertEqual(self.t()["state"], "Recheck")
        self.act("analyze")
        self.assertTrue(self.t()["analysis"]["conflicts"])
        self.assertEqual(len(self.t()["versions"]), 1)
        self.assertEqual(self.agent.calls, [])
        with self.assertRaises(Problem):
            self.act("analyze", USER)

    def test_edit_preview_approval_no_writes(self):
        self.h.phones = {}
        t = self.propose(EDIT)
        self.assertEqual(t["state"], "Approval")
        self.assertEqual(t["edit"]["changes"][0]["before"], 20)
        self.assertNotIn("do-not-copy", json.dumps(t))
        with self.assertRaises(Problem):
            self.act("approve", USER)
        self.act("approve")
        self.assertEqual(self.t()["state"], "Approved")
        for op in ("deploy", "undo", "disable"):
            with self.assertRaises(Problem):
                self.act(op)
        self.assertEqual(self.h.posts, [])
        self.act("run")
        self.assertEqual(self.t()["versions"][0]["edit"], t["edit"])

    def test_automation_patch_and_manual_revert(self):
        self.d.enabled = True
        self.propose(
            dict(
                EDIT,
                changes=[{"path": AUTO + "/conditions/0/after", "value": "00:30:00"}],
            )
        )
        self.act("deploy")
        self.assertEqual(self.t()["state"], "Installed")
        self.assertEqual(self.h.rules[AUTO]["conditions"][0]["after"], "00:30:00")
        self.act("undo")
        self.assertEqual(self.t()["state"], "Rolled back")
        self.assertEqual(self.h.rules[AUTO], BASE)

    def test_script_automatic_revert(self):
        self.d.enabled = True
        self.propose(EDIT)
        self.h.fail = True
        self.act("deploy")
        self.assertEqual(self.t()["state"], "Rolled back")
        self.assertEqual(self.h.rules[SCRIPT], RULE)

    def test_creation_automatic_revert(self):
        self.d.enabled = True
        self.propose(
            dict(
                PLAN_LIGHT,
                kind="door_reminder",
                sensor="binary_sensor.front_door",
                light="",
                minutes=3,
                brightness=0,
            )
        )
        with patch.object(self.h, "verify", side_effect=Problem("failure")):
            self.act("deploy")
        self.assertEqual(self.t()["state"], "Rolled back")
        self.assertEqual(self.h.configs, {})

    def test_drift_blocks_rollback(self):
        self.d.enabled = True
        self.propose(EDIT)
        self.act("deploy")
        self.h.rules[SCRIPT]["alias"] = "later change"
        self.act("undo")
        self.assertEqual(self.t()["state"], "Inspect")
        self.assertEqual(self.h.rules[SCRIPT]["alias"], "later change")

    def test_drift_blocks_approval(self):
        self.propose(EDIT)
        self.h.ui["demo-tablet"]["views"][0]["title"] = "Changed"
        self.act("approve")
        self.assertEqual(self.t()["state"], "Recheck")
        self.assertFalse(self.h.posts)

    def test_missing_and_invalid_targets(self):
        self.h.gaps = ["demo-guide"]
        self.assertEqual(self.propose(EDIT)["state"], "Conflict")
        self.assertEqual(
            self.propose(
                dict(
                    EDIT,
                    changes=[
                        {"path": SCRIPT + "/sequence/1/data/api_key", "value": "bad"}
                    ],
                )
            )["state"],
            "Paused",
        )
        self.h.editable.clear()
        self.assertEqual(self.propose(EDIT)["state"], "Paused")

    def test_automatic_fifo_and_cap(self):
        self.h.auto = {USER}
        self.h.limit = 2
        self.new(OTHER)
        self.assertEqual(self.t()["state"], "Submitted")
        self.new()
        first = self.t()
        self.new()
        second = self.t()
        self.new()
        self.assertEqual(self.t()["state"], "Paused")
        self.d.process()
        states = {t["id"]: t["state"] for t in self.d.rows()}
        self.assertEqual(states[first["id"]], "Conflict")
        self.assertEqual(states[second["id"]], "Queued")
        self.d.process()
        self.assertEqual(len(self.agent.calls), 4)

    def test_local_and_repo_links(self):
        self.h.phones[OWNER] = "notify.mobile_app_owner"
        for prefix in ("local", "abc12345"):
            with patch(
                "home.socket.gethostname", return_value=prefix + "-feature-desk"
            ):
                self.h.review_notice({"id": 123}, "Test")
            data = self.h.posts[-1][1]["data"]
            self.assertEqual(data["url"], "/hassio/ingress/" + prefix + "_feature_desk")
            self.assertEqual(data["actions"][0]["uri"], data["url"])
        with (
            patch("home.socket.gethostname", return_value="invalid"),
            self.assertRaises(Problem),
        ):
            self.h.review_notice({"id": 123}, "Test")

    @patch("home.socket.gethostname", return_value="abc12345-feature-desk")
    def test_mobile(self, hostname):
        self.h.phones[OWNER] = "notify.mobile_app_owner"
        self.propose(EDIT)
        path, payload = self.h.posts[0]
        self.assertEqual(path, "services/notify/mobile_app_owner")
        self.assertEqual(payload["data"]["actions"][0]["action"], "URI")
        self.assertNotIn("api_key", str(payload))
        self.act("approve")
        self.assertEqual(self.h.posts[-1][0], "services/notify/mobile_app_guest")

    def test_new_kinds(self):
        inv = self.h.inventory()
        item = {"id": 5}
        cfg = compile_plan(
            item,
            dict(PLAN_LIGHT, kind="clear_light", brightness=0, minutes=4),
            inv,
            None,
        )
        self.assertEqual(cfg["actions"][0]["action"], "light.turn_off")
        cfg = compile_plan(
            item, dict(PLAN_LIGHT, kind="scheduled_light", sensor="", end=""), inv, None
        )
        self.assertEqual(cfg["triggers"][0]["at"], "22:00:00")
        inv["binary_sensor.window"] = {"type": "window"}
        cfg = compile_plan(
            item,
            dict(
                PLAN_LIGHT,
                kind="window_reminder",
                light="",
                sensor="binary_sensor.window",
                brightness=0,
                minutes=4,
            ),
            inv,
            PHONE,
        )
        self.assertEqual(cfg["triggers"][0]["trigger"], "window.opened")
        t = self.propose(
            dict(
                PLAN_LIGHT,
                kind="dashboard_tile",
                sensor="",
                dashboard="demo-tablet",
                view="Hall",
            )
        )
        self.assertEqual(t["state"], "Design")
        self.assertEqual(t["tile"]["path"], "/views/0/sections/-")
        with self.assertRaises(Problem):
            self.act("deploy")

    def test_wire_discovery(self):
        def wire(kind, **params):
            if kind == "get_states":
                return list(self.h.scan().objects.values())
            if kind in ("script/config", "automation/config"):
                return {"config": self.h.rules[params["entity_id"]]}
            if kind == "lovelace/dashboards/list":
                return [{"url_path": p} for p in self.h.ui]
            if kind == "lovelace/config":
                return self.h.ui.get(params["url_path"])
            if kind == "config/area_registry/list":
                return [{"area_id": "hall", "name": "Hall"}]
            return []

        ctx = collect(self.h, wire)
        self.assertEqual(ctx.summary["views"], 2)
        self.assertEqual(ctx.summary["areas"], 1)
        self.assertIn(SCRIPT, ctx.trace({LIGHT}))
        with self.assertRaises(Problem):
            collect(self.h, Mock(return_value=None))

    def test_nested_schema(self):
        self.assertEqual(
            validate(dict(EDIT, requester_summary="", dashboard="", view=""), PLAN)[
                "kind"
            ],
            "edit",
        )
        with self.assertRaises(Problem):
            validate(
                dict(
                    EDIT,
                    requester_summary="",
                    dashboard="",
                    view="",
                    changes=[{"path": 1, "value": "12"}],
                ),
                PLAN,
            )


class DependencyTests(unittest.TestCase):
    def setUp(self):
        self.home = House()
        self.objects = self.home.scan().objects

    def snapshot(self, rules):
        return Snapshot(self.home, self.objects, rules, {})

    def test_shared_triggers_and_passive_observers_do_not_control_lights(self):
        triggers = [
            {"trigger": "homeassistant", "event": "start"},
            {"trigger": "event", "event_type": "demo_button"},
        ]
        other = "automation.test_appliance_manual_hold"
        observer = "automation.test_display"
        scan = self.snapshot(
            {
                AUTO: {"triggers": triggers, "actions": [{"action": SCRIPT}]},
                SCRIPT: RULE,
                other: {"triggers": triggers},
                observer: {"triggers": [{"trigger": "state", "entity_id": AUTO}]},
            }
        )
        warnings = " ".join(scan.conflicts(PLAN_LIGHT))
        self.assertIn(AUTO, warnings)
        self.assertIn(SCRIPT, warnings)
        self.assertNotIn(observer, warnings)
        self.assertNotIn(other, warnings)
        self.assertNotIn(other, scan.trace({LIGHT}))

    def test_event_emitters_and_transitive_calls_retain_control(self):
        sender = "automation.test_sender"
        unrelated = "automation.test_listener"
        wrapper = "script.test_caller"
        scan = self.snapshot(
            {
                sender: {"actions": [{"event": "demo_event"}]},
                unrelated: {
                    "triggers": [{"trigger": "event", "event_type": "demo_event"}]
                },
                AUTO: {
                    "triggers": [
                        {
                            "trigger": "event",
                            "event_type": ["demo_event", "another_event"],
                        }
                    ],
                    "actions": [
                        {"action": "script.turn_on", "target": {"entity_id": wrapper}}
                    ],
                },
                wrapper: {"sequence": [{"action": SCRIPT}]},
                SCRIPT: RULE,
            }
        )
        warnings = " ".join(scan.conflicts(PLAN_LIGHT))
        for entity in [AUTO, SCRIPT, sender, wrapper]:
            self.assertIn(entity, warnings)
        self.assertNotIn(unrelated, warnings)
        self.assertNotIn(unrelated, scan.links[AUTO])
        self.assertIn(AUTO, scan.links[sender])


class StartupTests(unittest.TestCase):
    def test_preview_health_summary(self):
        from server import preview_diagnostics

        agent = FakeAgent()
        home = House()
        home.gaps = ["private-name"]
        with tempfile.TemporaryDirectory() as work:
            app = Desk(Path(work) / "test.db", OWNER, home, agent, False)
            try:
                with patch("builtins.print") as log:
                    preview_diagnostics(app)
                output = str(log.call_args_list)
                self.assertIn("deployment=off signed_in=yes", output)
                self.assertIn("gaps=1", output)
                self.assertNotIn("private-name", output)
                self.assertNotIn(LIGHT, output)
                self.assertNotIn(OWNER, output)
                self.assertEqual(agent.calls, [])
                self.assertEqual(home.posts, [])
                self.assertEqual(app.latest["gaps"], home.gaps)
                self.assertEqual(app.view(USER).get("coverage"), None)
            finally:
                app.db.close()

    def test_scan_failure_and_skip(self):
        from server import preview_diagnostics

        app = Mock(owner=OWNER, enabled=True)
        app.scan.side_effect = Problem("private-text")
        with patch("builtins.print") as log:
            preview_diagnostics(app)
            app.enabled = False
            app.owner = ""
            preview_diagnostics(app)
            app.scan.assert_not_called()
            log.assert_not_called()
            app.owner = OWNER
            preview_diagnostics(app)
            self.assertIn("incomplete", str(log.call_args_list))
            self.assertNotIn("private-text", str(log.call_args_list))
