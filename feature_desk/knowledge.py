"""Build the dependency graph locally. Never give raw HA state dumps to the CLI."""

import hashlib
import json
import re
import time
from collections import defaultdict
from urllib.parse import urlsplit

ENTITY = re.compile(r"(?<![\w.])([a-z][a-z0-9_]*\.[a-z0-9_]+)\b")
SECRET = re.compile(
    r"(?i)(?:api[_ -]?key|token|password|webhook|secret|authorization|passcode|credential|private.key|latitude|longitude|bearer\s)"
)
PRIVATE = re.compile(
    r"(?i)https?://\S+|[\w.+-]+@[\w.-]+|\b[\da-f]{20,}\b|\b(?:\d{1,3}\.){3}\d{1,3}\b|\b\d{7,}\b|(?:notify\.mobile_app_|person\.|device_tracker\.|camera\.)[\w-]+"
)
FIELDS = {
    "alias",
    "description",
    "mode",
    "triggers",
    "trigger",
    "platform",
    "domain",
    "area_id",
    "label_id",
    "floor_id",
    "conditions",
    "condition",
    "actions",
    "action",
    "service",
    "target",
    "entity_id",
    "entity_ids",
    "sequence",
    "choose",
    "if",
    "then",
    "else",
    "default",
    "repeat",
    "while",
    "until",
    "for_each",
    "options",
    "behavior",
    "for",
    "state",
    "from",
    "to",
    "above",
    "below",
    "at",
    "before",
    "after",
    "hours",
    "minutes",
    "seconds",
    "duration",
    "delay",
    "timeout",
    "wait_for_trigger",
    "wait_template",
    "value_template",
    "event",
    "event_type",
    "data",
    "variables",
    "enabled",
    "id",
    "brightness_pct",
    "color_temp_kelvin",
    "transition",
    "entities",
    "type",
    "use_blueprint",
    "input",
    "path",
    "stop",
}


def digest(data):
    return hashlib.sha256(
        json.dumps(data, sort_keys=True, ensure_ascii=False, default=str).encode()
    ).hexdigest()


def walk(value, path=()):
    yield path, value
    if isinstance(value, (list, dict)):
        for k, v in enumerate(value) if isinstance(value, list) else value.items():
            yield from walk(v, (*path, k))


def refs(value):
    return set(ENTITY.findall(json.dumps(value, ensure_ascii=False)))


def clean_text(s, limit=450):
    return PRIVATE.sub(
        "[private]",
        "\n".join(line for line in str(s).splitlines() if not SECRET.search(line)),
    )[:limit]


def filtered(obj):
    # Avoid exposing comments, instructions, service data or templates containing a secret.
    if isinstance(obj, dict):
        return {
            k: filtered(v)
            for k, v in obj.items()
            if not SECRET.search(k) and clean_text(k) == k
        }
    if isinstance(obj, (list, tuple)):
        return [filtered(v) for v in obj]
    if isinstance(obj, str):
        return clean_text(obj, len(obj))
    return obj


def public_logic(value):
    if isinstance(value, dict):
        return {
            k: public_logic(v)
            for k, v in value.items()
            if k in FIELDS or ENTITY.fullmatch(k) and clean_text(k) == k
        }
    if isinstance(value, list):
        return [public_logic(v) for v in value]
    if isinstance(value, str):
        return clean_text(value)
    return value


def many(x):
    return x if isinstance(x, list) else [x] if x else []


def words(s):
    return {
        w
        for w in re.findall(r"[^\W_]{3,}", s.lower())
        if w
        not in {
            "the",
            "when",
            "turn",
            "home",
            "with",
            "for",
            "and",
            "light",
            "lights",
            "that",
            "this",
            "after",
            "from",
            "sensor",
            "automation",
            "room",
            "between",
            "please",
            "mode",
            "new",
            "motion",
            "how",
        }
    }


def scalar_edits(entity, cfg, allowed):
    """Offer narrowly typed, single-leaf changes. Never accept arbitrary model paths."""
    for path, row in walk(cfg):
        if not isinstance(row, dict):
            continue
        service = row.get("action", row.get("service"))
        target = row.get("target", {})
        if not isinstance(target, dict):
            continue
        targets = {x for x in many(target.get("entity_id")) if isinstance(x, str)}
        if (
            service == "light.turn_on"
            and targets
            and targets <= allowed
            and set(target) == {"entity_id"}
        ):
            data = row.get("data", {})
            if not isinstance(data, dict):
                continue
            for key, lo, hi in [("brightness_pct", 1, 100), ("transition", 0, 60)]:
                if type(data.get(key)) is int:
                    yield (*path, "data", key), data[key], lo, hi
        if row.get("condition") == "time" or row.get("trigger") == "time":
            for key in ("at", "after", "before"):
                if re.fullmatch(
                    r"(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d", str(row.get(key))
                ):
                    yield (*path, key), row[key], None, None


class Snapshot:
    def __init__(
        self, home, objects, configs, boards, registries=None, gaps=None, resources=None
    ):
        self.home = home
        self.objects = objects
        self.configs = configs
        self.boards = boards
        self.gaps = gaps or []
        self.inventory = home.from_states(objects.values())
        self.when = int(time.time())
        self.registry = registries or {}
        self.card_index = []
        self.area_names = {}
        self.reg = {x["entity_id"]: x for x in self.registry.get("entity", [])}
        entity_ids = {row["id"]: e for e, row in self.reg.items() if row.get("id")}
        devices = {d["id"]: d for d in self.registry.get("device", [])}
        areas = {a["area_id"]: a for a in self.registry.get("area", [])}
        self.targets = defaultdict(set)
        self.groups = {}
        self.helpers = {}
        for e, obj in objects.items():
            a = obj.get("attributes", {})
            if isinstance(a.get("entity_id"), list) and e.startswith(
                ("light.", "switch.", "group.")
            ):
                self.groups[e] = set(a["entity_id"])
            if e.startswith(("input_", "timer.", "schedule.", "counter.", "group.")):
                self.helpers[e] = {
                    k: a[k]
                    for k in (
                        "options",
                        "duration",
                        "min",
                        "max",
                        "step",
                        "unit_of_measurement",
                    )
                    if k in a
                }
            row = self.reg.get(e, {})
            device = devices.get(row.get("device_id"), {})
            area = row.get("area_id") or device.get("area_id")
            zone = areas.get(area, {})
            if zone.get("name"):
                self.area_names[e] = clean_text(zone["name"], 70)
            for key, val in (
                ("area_id", area),
                ("device_id", row.get("device_id")),
                ("floor_id", zone.get("floor_id")),
            ):
                if val:
                    self.targets[key, val].add(e)
            for tag in [
                *(row.get("labels") or []),
                *(device.get("labels") or []),
                *(zone.get("labels") or []),
            ]:
                self.targets["label_id", tag].add(e)
        self.links = {}
        self.dynamic = set()
        self.writes = defaultdict(set)
        self.calls = defaultdict(set)
        listeners = defaultdict(set)
        emitters = defaultdict(set)
        for e, c in configs.items():
            self.links[e] = refs(c)
            if e.startswith("scene."):
                self.writes[e].update(c.get("entities", {}))
            for _, r in walk(c):
                if not isinstance(r, dict):
                    continue
                # A shared trigger is not a call. Connect only actual event
                # producers to listeners. Core start/shutdown are trigger values.
                trigger = r.get("trigger", r.get("platform"))
                if trigger == "event":
                    for event in many(r.get("event_type")):
                        if isinstance(event, str):
                            listeners[event].add(e)
                if trigger is None and isinstance(r.get("event"), str):
                    emitters[r["event"]].add(e)
                if "use_blueprint" in r:
                    self.dynamic.add(e)
                # HA device actions may use registry entry IDs instead of entity IDs.
                if r.get("domain") in ("light", "switch") and r.get("type") in (
                    "turn_on",
                    "turn_off",
                    "toggle",
                    "brightness_increase",
                    "brightness_decrease",
                    "flash",
                    "set_position",
                ):
                    found = set()
                    for value in many(r.get("entity_id")):
                        if isinstance(value, str):
                            dest = entity_ids.get(value, value)
                            if ENTITY.fullmatch(dest):
                                found.add(dest)
                    device = r.get("device_id")
                    if not found and isinstance(device, str):
                        found.update(self.targets.get(("device_id", device), set()))
                    if not found:
                        self.dynamic.add(e)
                    self.links[e].update(found)
                    self.writes[e].update(found)
                service = r.get("action", r.get("service", ""))
                if not isinstance(service, str):
                    continue
                if "{{" in service:
                    self.dynamic.add(e)
                if not service.startswith(
                    (
                        "light.",
                        "homeassistant.",
                        "switch.",
                        "scene.",
                        "script.",
                        "automation.trigger",
                    )
                ):
                    continue
                if service in configs:
                    self.links[e].add(service)
                    if service.startswith("script."):
                        self.calls[e].add(service)
                target = r.get("target") or r.get("data") or r
                if not isinstance(target, dict):
                    self.dynamic.add(e)
                    continue
                found = set()
                for key in (
                    "area_id",
                    "floor_id",
                    "device_id",
                    "label_id",
                    "entity_id",
                ):
                    for dest in many(target.get(key)):
                        if not isinstance(dest, str) or "{" in dest or dest == "all":
                            self.dynamic.add(e)
                            continue
                        if key == "entity_id":
                            found.update(ENTITY.findall(dest))
                        else:
                            expanded = self.targets.get((key, dest), set())
                            if not expanded:
                                self.dynamic.add(e)
                            found.update(expanded)
                if not found and service.startswith(
                    ("light.", "homeassistant.", "switch.")
                ):
                    self.dynamic.add(e)
                self.links[e].update(found)
                self.writes[e].update(found)
                if service in (
                    "script.turn_on",
                    "scene.turn_on",
                    "automation.trigger",
                    "homeassistant.turn_on",
                    "homeassistant.toggle",
                ):
                    self.calls[e].update(found & configs.keys())
        for event, producers in emitters.items():
            for e in producers:
                targets = listeners[event] - {e}
                self.links[e].update(targets)
                self.calls[e].update(targets)
        self.ui = []
        self.guide = []
        self.cards = set()
        self.locations = []
        for path, cfg in boards.items():
            for v, view in enumerate(cfg.get("views", [])):
                if not isinstance(view, dict):
                    continue
                title = clean_text(view.get("title") or view.get("path") or str(v), 80)
                place = path + " / " + title
                self.locations.append((path, v, title))
                for pointer, obj in walk(view):
                    if not isinstance(obj, dict):
                        continue
                    kind = obj.get("type", "")
                    if not isinstance(kind, str):
                        continue
                    if kind.startswith("custom:"):
                        self.cards.add(kind)
                    if kind and kind not in (
                        "sections",
                        "grid",
                        "horizontal-stack",
                        "vertical-stack",
                        "conditional",
                    ):
                        info = {
                            k: obj[k]
                            for k in (
                                "entity",
                                "name",
                                "title",
                                "heading",
                                "icon",
                                "type",
                                "card_type",
                                "show_state",
                                "layout",
                                "view_layout",
                                "grid_options",
                                "features",
                            )
                            if k in obj and len(str(obj[k])) < 240
                        }
                        for action in (
                            "tap_action",
                            "hold_action",
                            "double_tap_action",
                        ):
                            spec = obj.get(action)
                            if isinstance(spec, dict):
                                info[action] = {
                                    k: spec[k]
                                    for k in (
                                        "action",
                                        "service",
                                        "perform_action",
                                        "navigation_path",
                                    )
                                    if k in spec
                                }
                        if "visibility" in obj:
                            info["conditional"] = True
                        self.card_index.append(
                            (place, "/".join(map(str, pointer)), refs(obj), info)
                        )
                    if kind == "markdown" and isinstance(obj.get("content"), str):
                        self.guide.append((place, obj["content"]))
                self.ui.append(
                    (
                        place,
                        refs(view),
                        sorted(
                            {
                                c.get("type")
                                for _, c in walk(view)
                                if isinstance(c, dict)
                                and isinstance(c.get("type"), str)
                                and c["type"].startswith("custom:")
                            }
                        ),
                    )
                )
        self.resources = sorted(
            {
                clean_text(urlsplit(str(r.get("url", ""))).path.split("/")[-1], 100)
                for r in resources or []
            }
        )
        self.options = {}
        for e in sorted(home.editable & configs.keys()):
            if not e.startswith(("automation.", "script.")):
                continue
            if e in self.dynamic:
                continue
            for path, old, low, high in scalar_edits(e, configs[e], home.entities):
                self.options[e + "/" + "/".join(map(str, path))] = (
                    e,
                    path,
                    old,
                    low,
                    high,
                )
        self.fingerprint = digest(
            [
                configs,
                boards,
                self.helpers,
                self.inventory,
                self.area_names,
                {
                    k: v.get("disabled_by")
                    for k, v in self.reg.items()
                    if k.startswith(("automation.", "script."))
                },
                {k: sorted(v) for k, v in self.groups.items()},
                {k: sorted(v) for k, v in self.writes.items()},
                sorted(self.dynamic),
                {str(k): sorted(v) for k, v in self.targets.items()},
                resources,
                sorted(self.gaps),
                sorted(self.options),
                sorted(home.entities),
                {
                    k: objects[k].get("state")
                    for k in configs
                    if k.startswith("automation.") and k in objects
                },
            ]
        )
        self.summary = {
            "at": self.when,
            "version": self.fingerprint[:12],
            "automations": sum(k.startswith("automation.") for k in configs),
            "scripts": sum(k.startswith("script.") for k in configs),
            "scenes": sum(k.startswith("scene.") for k in configs),
            "helpers": len(self.helpers),
            "dashboards": sorted(boards),
            "views": len(self.ui),
            "guide_blocks": len(self.guide),
            "custom_cards": sorted(self.cards),
            "gaps": self.gaps,
            "dynamic": sorted(self.dynamic),
            "eligible": sorted(self.options),
            "areas": len(areas),
            "entities": len(objects),
            "resources": self.resources,
            "disabled": sorted(
                k
                for k, v in self.reg.items()
                if v.get("disabled_by") and k.startswith(("automation.", "script."))
            ),
            "modes": sorted(
                {
                    v
                    for k, row in self.helpers.items()
                    if k.startswith("input_select.") and k.endswith("_mode")
                    for v in row.get("options", [])
                    if isinstance(v, str)
                }
            ),
        }

    def family(self, seeds):
        result = set(seeds)
        while True:
            before = len(result)
            for group, members in self.groups.items():
                if group in result or result & members:
                    result.update({group} | members)
            if len(result) == before:
                return result

    def trace(self, seeds):
        family = self.family(seeds)
        related = {k for k, v in self.links.items() if v & family or k in family}
        # Follow callers, script invocations and scenes, including indirect chains.
        while True:
            size = len(related)
            for k, edges in self.links.items():
                if k in related:
                    related.update(edges & self.configs.keys())
                elif edges & related:
                    related.add(k)
            if size == len(related):
                return related

    def focus(self, ticket, extra=()):
        discussion = [
            h["note"]
            for h in ticket.get("history", [])
            if h.get("state") in ("Clarify", "Submitted") and h.get("note")
        ][-10:]
        prompt = " ".join([ticket["title"], ticket["description"], *discussion])
        terms = words(prompt)
        eligible = set(self.inventory) | self.home.editable
        seeds = {e for e in eligible if words(e) & terms or e in prompt} | set(extra)
        if not seeds:
            seeds = eligible
        family = self.family(seeds)
        related = self.trace(family)
        related.update(k for k in self.configs if words(k) & terms)
        # Pull strings from the household guide even if the request uses a room name only.
        related |= self.trace(related)
        names = sorted(
            related,
            key=lambda k: (
                k not in seeds,
                not bool(self.writes[k] & family),
                -len(words(k) & terms),
                not bool(self.links[k] & family),
                k,
            ),
        )
        guide = sorted(
            (
                (len(refs(txt) & family) * 10 + len(terms & words(txt)), place, txt)
                for place, txt in self.guide
                if place.partition(" / ")[0] in self.home.required_boards
                or "guide" in place.lower()
                or refs(txt) & family
            ),
            reverse=True,
        )
        guide = [(p, clean_text(x, 2100)) for score, p, x in guide if score][:5]
        ui = [
            (loc, cards[:10])
            for loc, entities, cards in self.ui
            if entities & (family | related) or terms & words(loc)
        ]
        options = {
            k: old
            for k, (e, _, old, _, _) in self.options.items()
            if e in related or e in seeds
        }
        subset = {}
        budget = 38000
        trimmed = []
        for e in names:
            cfg = json.dumps(
                public_logic(self.configs[e]), ensure_ascii=False, separators=(",", ":")
            )
            size = min(9000, budget)
            if len(cfg) > size:
                trimmed.append(e)
            if size > 0:
                subset[e] = cfg[:size]
                budget -= min(size, len(cfg))
        refs_used = family | set().union(*(self.links[e] for e in related))
        rules = {
            k: v
            for k, v in self.helpers.items()
            if k in refs_used or (k.startswith("input_select.") and k.endswith("_mode"))
        }
        cards = sorted(
            [
                (len(ids & family) * 10 + len(terms & words(loc)), loc, pointer, info)
                for loc, pointer, ids, info in self.card_index
                if ids & family or terms & words(loc)
            ],
            key=lambda row: -row[0],
        )
        return filtered(
            {
                "logic": subset,
                "dependencies": names[:100],
                "helpers": rules,
                "dashboard_cards": [
                    {"view": loc, "path": pointer, "card": info}
                    for _, loc, pointer, info in cards[:24]
                ],
                "view_directory": [(p, t) for p, _, t in self.locations][:160],
                "resources": self.resources[:50],
                "rooms": {
                    e: self.area_names[e] for e in family if e in self.area_names
                },
                "controller_states": {
                    e: self.objects[e]["state"]
                    for e in names
                    if e.startswith("automation.") and e in self.objects
                },
                "catalog": sorted(self.configs)[:200],
                "guide": guide,
                "dashboard_views": ui[:40],
                "dashboard_names": sorted(self.boards),
                "groups": {k: sorted(v) for k, v in self.groups.items() if k in family},
                "edit_choices": options,
                "partial": self.gaps[:30],
                "dynamic": sorted(related & self.dynamic),
                "abridged": trimmed,
                "house_rules": self.home.household_rules,
            }
        )

    def report(self, context):
        return dict(
            **self.summary,
            controls=context["dashboard_cards"],
            related=context["dependencies"],
            ui=[p for p, _ in context["dashboard_views"]],
            guide=[{"source": s, "excerpt": v} for s, v in context["guide"]],
            abridged=context["abridged"],
            groups=context["groups"],
        )

    def conflicts(self, plan):
        result = []
        kind = plan["kind"]
        target = plan.get("light", "")
        sensor = plan.get("sensor", "")
        if kind == "edit":
            for item in plan.get("changes", []):
                entity = item["path"].partition("/")[0]
                if entity in self.dynamic:
                    result.append("Dynamic rule. Review manually.")
        if self.gaps:
            result.append("Incomplete scan. Review missing sources before approval.")
        if sensor in self.home.excluded:
            result.append(
                sensor
                + " is excluded by household policy. Use the approved alternative."
            )
        hazard = re.compile(
            r"stuck|do not use|not.{0,14}used|unreliable|avoid using", re.IGNORECASE
        )
        for place, txt in self.guide:
            if (
                sensor
                and sensor in txt
                and any(
                    sensor in refs(sentence) and hazard.search(sentence)
                    for sentence in re.split(r"\.\s+|\n", txt)
                )
            ):
                result.append(
                    f"Sensor warning in {place} for {sensor}. Check the documented alternative."
                )
                break
        if target and kind in ("motion_light", "clear_light", "scheduled_light"):
            group = self.family({target})
            controllers = {
                e
                for e, v in self.writes.items()
                if v & group and not e.startswith("scene.")
            }
            controllers.update(
                e for e, v in self.links.items() if e in self.dynamic and v & group
            )
            # Follow directed calls upstream. Passive state references, observers
            # and sibling listeners can inform context without being controllers.
            effective = controllers | {
                e
                for e, v in self.writes.items()
                if e.startswith("scene.") and v & group
            }
            while True:
                upstream = {
                    e
                    for e, destinations in self.calls.items()
                    if destinations & effective
                }
                if upstream <= effective:
                    break
                effective.update(upstream)
            callers = effective - controllers
            callers = {e for e in callers if not e.startswith("scene.")}
            for member in self.dynamic:
                if "light.turn_" in str(self.configs[member]) and not any(
                    ref.startswith("light.") for ref in self.writes[member]
                ):
                    result.append(
                        "Check unresolved light targets in "
                        + member
                        + " before proceeding."
                    )
            if controllers or callers:
                result.append(
                    "Existing control of "
                    + target
                    + " or a member bulb: "
                    + ", ".join((sorted(controllers) + sorted(callers))[:12])
                    + ". Modify the existing logic instead."
                )
            guards = [
                k
                for k, refs_used in self.links.items()
                if (refs_used & group or k in effective)
                and re.search("protect_manual|manual_hold|override", k)
            ]
            if guards:
                result.append(
                    "Preserve manual overrides in "
                    + ", ".join(sorted(guards)[:6])
                    + "."
                )
        if kind in ("door_reminder", "window_reminder"):
            existing = [
                k
                for k, v in self.links.items()
                if sensor in v and "notify." in str(self.configs[k])
            ]
            if existing:
                result.append("Possible duplicate reminder in " + ", ".join(existing))
        return result
