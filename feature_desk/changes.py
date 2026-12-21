"""Constrained patches, fresh preconditions, readback and compensating changes."""

import re
import time
from copy import deepcopy

from home import Problem
from knowledge import digest


def at(node, path):
    for k in path:
        node = node[k]
    return node


def change_value(node, path, value):
    at(node, path[:-1])[path[-1]] = value


def build_edit(scan, plan):
    changes = []
    resource = None
    for item in plan["changes"]:
        option = scan.options.get(item["path"])
        if not option:
            raise Problem("Field is outside the editable rules.")
        entity, path, old, low, high = option
        if (
            resource
            and entity != resource
            or any(c["path"] == list(path) for c in changes)
        ):
            raise Problem("Use distinct fields on a single rule.")
        resource = entity
        new = item["value"]
        if low is not None:
            if not re.fullmatch("[0-9]{1,3}", new) or not low <= int(new) <= high:
                raise Problem("Numeric change outside its safe range.")
            new = int(new)
        elif not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d", new):
            raise Problem("Expected a time in HH:MM:SS.")
        if old == new:
            raise Problem("Requested value is unchanged.")
        changes.append({"path": list(path), "before": old, "after": new})
    if not resource:
        raise Problem("No edit specified.")
    domain, _, slug = resource.partition(".")
    if domain == "automation":
        key = scan.objects[resource]["attributes"].get("id")
        if scan.objects[resource]["state"] != "on":
            raise Problem("Editing an inactive automation is blocked.")
    else:
        key = scan.reg.get(resource, {}).get("unique_id") or slug
    if not isinstance(key, str) or not re.fullmatch("[a-zA-Z0-9_-]+", key):
        raise Problem("No stable configuration key.")
    path = f"config/{domain}/config/{key}"
    before = scan.home.request(path, missing=True)
    if not before or before != scan.configs[resource]:
        raise Problem(
            "The editor definition and loaded rule differ. Check the source in Home Assistant."
        )
    after = deepcopy(before)
    for c in changes:
        change_value(after, c["path"], c["after"])
    return {
        "resource": resource,
        "path": path,
        "changes": changes,
        "base": digest(before),
        "result": digest(after),
    }


def tile(scan, plan):
    match = [
        (p, i)
        for p, i, n in scan.locations
        if p == plan["dashboard"] and n == plan["view"]
    ]
    entity = plan["sensor"] or plan["light"]
    if len(match) != 1 or entity not in scan.inventory:
        raise Problem("Choose one existing dashboard view and one allowed entity.")
    board, i = match[0]
    view = scan.boards[board]["views"][i]
    card = {"type": "tile", "entity": entity, "tap_action": {"action": "more-info"}}
    if view.get("type") == "sections":
        return {
            "dashboard": board,
            "path": f"/views/{i}/sections/-",
            "add": {"type": "grid", "cards": [card]},
        }
    if view.get("type") in (None, "masonry"):
        return {"dashboard": board, "path": f"/views/{i}/cards/-", "add": card}
    raise Problem("Custom panel or layout needs a manual dashboard change.")


def edit_body(home, edit, reverse=False):
    current = home.request(edit["path"], missing=True)
    if digest(current) != edit["result" if reverse else "base"]:
        raise Problem("Rule has changed. No overwrite attempted.")
    body = deepcopy(current)
    for c in edit["changes"]:
        change_value(body, c["path"], c["before" if reverse else "after"])
    if digest(body) != edit["base" if reverse else "result"]:
        raise Problem("The patch does not reproduce the reviewed definition.")
    return body


def verify_edit(home, edit, undo=False):
    expected = edit["base" if undo else "result"]
    domain = edit["resource"].partition(".")[0]
    for i in range(6):
        result = home.loaded(edit["resource"])
        if result and digest(result) == expected:
            if digest(home.request(edit["path"], missing=True)) != expected:
                break
            state = home.request("states/" + edit["resource"])["state"]
            if state == "on" or domain == "script" and state == "off":
                return edit["resource"]
        if i != 5:
            time.sleep(1)
    raise Problem("Could not verify the saved and running rule.")


def undo(home, t):
    edit = t.get("edit")
    if edit:
        body = edit_body(home, edit, True)
        home.request(edit["path"], body)
        verify_edit(home, edit, True)
    else:
        if home.config(t) != dict(t["config"], id=t["key"]):
            raise Problem("Live configuration differs. No rollback attempted.")
        home.remove_created(t)
        if home.config(t) is not None:
            raise Problem("Removal could not be verified.")
        for i in range(6):
            if not any(
                r["entity_id"].startswith("automation.")
                and r["attributes"].get("id") == t["key"]
                for r in home.request("states")
            ):
                return
            if i != 5:
                time.sleep(1)
        raise Problem("Automation still loaded. Inspect manually.")


def describe_for_model(t, phone):
    if t.get("edit"):
        return {"resource": t["edit"]["resource"], "changes": t["edit"]["changes"]}
    if t.get("tile"):
        return t["tile"]
    if not t.get("config"):
        return {"advisory": t["plan"]["summary"]}
    cfg = deepcopy(t["config"])
    if phone and cfg["actions"][0]["action"] == phone:
        cfg["actions"][0]["action"] = "notify.requester"
    return cfg
