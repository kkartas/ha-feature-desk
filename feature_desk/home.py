"""Small allowlisted automation compiler. The model never emits executable YAML."""

import json
import re
import socket
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen


class Problem(Exception):
    """Safe to show to the owner."""


def compile_plan(ticket, plan, inventory, phone):
    kind = plan["kind"]
    sensor, light = plan["sensor"], plan["light"]
    delay, level = plan["minutes"], plan["brightness"]
    if type(delay) is not int or type(level) is not int:
        raise Problem("Invalid numeric parameters.")
    start, end = plan["start"], plan["end"]
    clock = r"(?:[01]\d|2[0-3]):[0-5]\d"
    if not all(re.fullmatch(clock, t) for t in (start, end) if t):
        raise Problem("Invalid time.")
    conditions = []
    if kind == "scheduled_light":
        if sensor or not start or end:
            raise Problem("Scheduled lighting needs a single start time.")
        trigger = {"trigger": "time", "at": start + ":00"}
    else:
        device = inventory.get(sensor)
        if not device or not sensor.startswith("binary_sensor."):
            raise Problem("Sensor unavailable or outside the allowed inventory.")
        source = device["type"]
        trigger = {"target": {"entity_id": sensor}}
        if start or end:
            if not start or not end or start == end:
                raise Problem("Invalid time window.")
            conditions = [
                {"condition": "time", "after": start + ":00", "before": end + ":00"}
            ]
        if kind in ("motion_light", "clear_light"):
            if source not in ("motion", "occupancy"):
                raise Problem("Motion or occupancy required.")
            trigger["trigger"] = source + (
                ".cleared" if kind == "clear_light" else ".detected"
            )
        elif (
            kind in ("door_reminder", "window_reminder")
            and source == kind.partition("_")[0]
        ):
            trigger["trigger"] = source + ".opened"
        else:
            raise Problem("Unsupported sensor or request.")
    if kind in ("clear_light", "door_reminder", "window_reminder"):
        if not 1 <= delay <= 59:
            raise Problem("Use a delay of 1–59 minutes.")
        trigger["options"] = {"for": f"00:{delay:02}:00"}
    elif delay:
        raise Problem("Unexpected delay.")
    if kind in ("motion_light", "clear_light", "scheduled_light"):
        if (
            not light.startswith("light.")
            or inventory.get(light, {}).get("type") != "light"
        ):
            raise Problem("Light unavailable or outside the allowed inventory.")
        if (
            not 0 <= level <= 100
            or level
            and (not inventory[light]["dimmable"] or kind == "clear_light")
        ):
            raise Problem("Unsupported brightness.")
        action = {
            "action": "light.turn_off" if kind == "clear_light" else "light.turn_on",
            "target": {"entity_id": light},
        }
        if level:
            action["data"] = {"brightness_pct": level}
        label = {
            "motion_light": "Motion lighting",
            "scheduled_light": "Scheduled lighting",
            "clear_light": "Vacancy lighting",
        }[kind]
    else:
        if light or level or not phone:
            raise Problem("A personal phone mapping is required.")
        label = source.title() + " reminder"
        action = {
            "action": phone,
            "data": {
                "title": label,
                "message": f"{sensor} has been open for {delay} min.",
            },
        }
    return {
        "alias": f"Feature Desk {ticket['id']} • {label}",
        "triggers": [trigger],
        "conditions": conditions,
        "actions": [action],
        "mode": "single",
    }


class Home:
    def __init__(self, token, options):
        self.token = token
        self.entities = set(options.get("entities", []))
        self.editable = set(options.get("editable", []))
        self.excluded = set(options.get("excluded_sensors", []))
        self.household_rules = (options.get("household_rules") or "")[:2500]
        self.owner = options.get("owner_id", "")
        self.auto = set(options.get("auto_users", []))
        if any(not re.fullmatch("[a-f0-9]{32}", x) for x in self.auto):
            raise Problem("Invalid auto-processing user ID.")
        self.revision_limit = options.get("revision_limit", 1)
        if type(self.revision_limit) is not int or not 0 <= self.revision_limit <= 2:
            raise Problem("Revision limit must be between 0 and 2.")
        self.limit = options.get("daily_limit", 4)
        if type(self.limit) is not int or not 0 <= self.limit <= 40:
            raise Problem("Daily limit must be between 0 and 40.")
        self.required_boards = set(options.get("required_dashboards", []))
        self.phones = {}
        for row in options.get("phones", []):
            uid, action = row["user_id"], row["action"]
            if (
                not re.fullmatch("[a-f0-9]{32}", uid)
                or uid in self.phones
                or not re.fullmatch("notify[.]mobile_app_[a-z0-9_]+", action)
            ):
                raise Problem("Invalid or duplicate phone mapping.")
            self.phones[uid] = action

    def request(self, path, body=None, missing=False, *, method=None):
        req = Request(
            "http://supervisor/core/api/" + path,
            None if body is None else json.dumps(body).encode(),
            {
                "Authorization": "Bearer " + self.token,
                "Content-Type": "application/json",
            },
            method=method,
        )
        try:
            with urlopen(req, timeout=10) as response:
                return json.load(response)
        except HTTPError as exc:
            if exc.code == 404 and missing:
                return None
            raise Problem(f"Home Assistant returned HTTP {exc.code}.") from None
        except (OSError, ValueError):
            raise Problem(
                "Could not confirm the response from Home Assistant."
            ) from None

    def inventory(self, *, discover=False):
        return self.from_states(self.request("states"), discover=discover)

    def from_states(self, states, *, discover=False):
        found = {}
        for obj in states:
            entity = obj["entity_id"]
            if (not discover and entity not in self.entities) or not re.fullmatch(
                r"(binary_sensor|light)\.[a-z0-9_]+", entity
            ):
                continue
            if obj["state"] not in ("on", "off"):
                continue
            attrs = obj["attributes"]
            if entity.startswith("light."):
                found[entity] = {
                    "type": "light",
                    "dimmable": bool(
                        set(attrs.get("supported_color_modes") or [])
                        - {"onoff", "unknown"}
                    ),
                }
            elif attrs.get("device_class") in ("motion", "occupancy", "door", "window"):
                found[entity] = {"type": attrs["device_class"]}
        return found

    def discover(self):
        actions = sorted(
            "notify." + name
            for domain in self.request("services")
            if domain["domain"] == "notify"
            for name in domain["services"]
            if re.fullmatch("mobile_app_[a-z0-9_]+", name)
        )
        return {"devices": self.inventory(discover=True), "actions": actions}

    def notify(self, ticket, message):
        phone = self.phones.get(ticket["uid"])
        if not phone:
            return "No phone mapped"
        try:
            self.request(
                "services/" + phone.replace(".", "/"),
                {"title": "Feature Desk #" + str(ticket["id"]), "message": message},
            )
            return "Sent to Home Assistant"
        except Problem:
            return "Notification failed"

    def scan(self):
        from scan import scan

        return scan(self)

    def loaded(self, entity):
        from scan import session

        with session(self.token) as call:
            return (call(entity.split(".")[0] + "/config", entity_id=entity) or {}).get(
                "config"
            )

    def remove_created(self, t):
        if not re.fullmatch("feature_desk_[a-f0-9]{32}", t["key"]):
            raise Problem("Unknown automation ID.")
        self.request("config/automation/config/" + t["key"], method="DELETE")

    def review_notice(self, ticket, message):
        phone = self.phones.get(self.owner)
        if not phone:
            return "No owner phone mapped"
        # Supervisor assigns a hostname by converting underscores in the slug to dashes.
        slug = socket.gethostname().replace("-", "_")
        if not re.fullmatch(r"(?:local|[0-9a-f]{8})_feature_desk", slug):
            raise Problem("Could not identify the Feature Desk Ingress link.")
        url = "/hassio/ingress/" + slug
        self.request(
            "services/" + phone.replace(".", "/"),
            {
                "title": "Feature Desk #" + str(ticket["id"]),
                "message": message,
                "data": {
                    "tag": "feature-desk-" + str(ticket["id"]),
                    "url": url,
                    "clickAction": url,
                    "actions": [
                        {"action": "URI", "title": "Review request", "uri": url}
                    ],
                },
            },
        )
        return "Sent to owner phone"

    def config(self, ticket):
        return self.request("config/automation/config/" + ticket["key"], missing=True)

    def verify(self, ticket, desired="on"):
        if self.config(ticket) != dict(ticket["config"], id=ticket["key"]):
            raise Problem(
                "Stored automation is missing or differs from the approved version."
            )
        for attempt in range(6):
            for obj in self.request("states"):
                if (
                    obj["entity_id"].startswith("automation.")
                    and obj["attributes"].get("id") == ticket["key"]
                    and obj["state"] == desired
                ):
                    return obj["entity_id"]
            if attempt < 5:
                time.sleep(1)
        raise Problem("Automation state not confirmed. Inspect it in Home Assistant.")

    def deploy(self, ticket):
        if self.config(ticket) is not None:
            raise Problem("Automation ID already exists. No overwrite attempted.")
        self.request("config/automation/config/" + ticket["key"], ticket["config"])
        return self.verify(ticket)

    def disable(self, ticket):
        entity = self.verify(ticket)
        self.request("services/automation/turn_off", {"entity_id": entity})
        self.verify(ticket, "off")
