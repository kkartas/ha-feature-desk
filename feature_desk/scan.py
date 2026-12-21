"""Read-only inventory via the Supervisor's authenticated WebSocket proxy."""

import json
import re
from contextlib import contextmanager
from time import monotonic

from home import Problem
from knowledge import Snapshot


@contextmanager
def session(token):
    from websockets.sync.client import connect

    try:
        with connect(
            "ws://supervisor/core/websocket",
            proxy=None,
            open_timeout=8,
            close_timeout=2,
            max_size=16 * 1024 * 1024,
        ) as ws:

            def receive():
                return json.loads(ws.recv(timeout=12))

            if receive().get("type") != "auth_required":
                raise Problem("Unexpected Supervisor handshake.")
            ws.send(json.dumps({"type": "auth", "access_token": token}))
            if receive().get("type") != "auth_ok":
                raise Problem("Core API access was denied.")
            seq = 0
            started = monotonic()

            def call(kind, **fields):
                nonlocal seq
                if monotonic() - started > 100:
                    raise Problem(
                        "The home scan took too long. Retry when Home Assistant is idle."
                    )
                seq += 1
                ws.send(json.dumps(dict(type=kind, id=seq, **fields)))
                r = receive()
                if r.get("id") != seq or r.get("type") != "result":
                    raise Problem("Unexpected Core reply.")
                return r.get("result") if r.get("success") else None

            yield call
    except Problem:
        raise
    except Exception as exc:
        raise Problem(
            "Home Assistant context unavailable. Check the Core API connection."
        ) from exc


def collect(home, call):
    states = call("get_states")
    if not isinstance(states, list) or not states:
        raise Problem("Could not read the home inventory.")
    objects = {s["entity_id"]: s for s in states}
    gaps = []
    configs = {}
    boards = {}
    registries = {}
    for name in ("entity", "device", "area", "floor", "label"):
        rows = call(f"config/{name}_registry/list")
        if rows is None:
            gaps.append(name + " registry")
        registries[name] = rows or []
    for entity, obj in objects.items():
        domain = entity.partition(".")[0]
        if domain in ("automation", "script"):
            result = call(domain + "/config", entity_id=entity)
            cfg = (result or {}).get("config")
            if isinstance(cfg, dict):
                configs[entity] = cfg
            else:
                gaps.append(entity)
        if domain == "scene":
            attrs = obj["attributes"]
            key = attrs.get("id")
            cfg = None
            if key and re.fullmatch(r"[a-zA-Z0-9_-]+", str(key)):
                cfg = home.request("config/scene/config/" + str(key), missing=True)
            if not cfg:
                cfg = {"entities": {e: {} for e in attrs.get("entity_id", [])}}
                gaps.append(entity + " (membership only)")
            configs[entity] = cfg
    dashboards = call("lovelace/dashboards/list")
    if dashboards is None:
        gaps.append("dashboard list")
    for board in [{"url_path": None, "title": "Overview"}] + (dashboards or []):
        path = board.get("url_path")
        data = call("lovelace/config", url_path=path)
        if isinstance(data, dict):
            boards[path or "default"] = data
        elif path and path != "map":
            gaps.append("dashboard " + path)
    for path in sorted(home.required_boards - boards.keys()):
        if "dashboard " + path not in gaps:
            gaps.append("dashboard " + path)
    resources = call("lovelace/resources")
    if resources is None:
        gaps.append("dashboard resources")
    return Snapshot(home, objects, configs, boards, registries, gaps, resources or [])


def scan(home):
    with session(home.token) as call:
        return collect(home, call)
