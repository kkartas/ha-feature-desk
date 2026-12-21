"""Use an authenticated local WebSocket server as a stand-in for the Supervisor."""

import json
import unittest
from threading import Thread
from unittest.mock import patch

from home import Home
from scan import scan
from websockets.sync.client import connect
from websockets.sync.server import serve


class SocketTest(unittest.TestCase):
    def test_ingress(self):
        requests = []

        def fixture(ws):
            ws.send(json.dumps({"type": "auth_required"}))
            auth = json.loads(ws.recv())
            if auth != {"type": "auth", "access_token": "fake-token"}:
                ws.close()
                return
            ws.send(json.dumps({"type": "auth_ok"}))
            for raw in ws:
                msg = json.loads(raw)
                kind = msg["type"]
                requests.append(kind)
                result = []
                if kind == "get_states":
                    result = [
                        {
                            "entity_id": "automation.test",
                            "state": "on",
                            "attributes": {"id": "x"},
                        },
                        {"entity_id": "script.test", "state": "off", "attributes": {}},
                    ]
                if kind in ("script/config", "automation/config"):
                    result = {"config": {"alias": "Test"}}
                if kind == "lovelace/dashboards/list":
                    result = [{"url_path": "demo-guide"}]
                if kind == "lovelace/config":
                    result = {"views": [{"title": "Test"}]}
                ws.send(
                    json.dumps(
                        {
                            "type": "result",
                            "id": msg["id"],
                            "success": True,
                            "result": result,
                        }
                    )
                )

        with serve(fixture, "127.0.0.1", 0) as listener:
            port = listener.socket.getsockname()[1]
            thread = Thread(target=listener.serve_forever, daemon=True)
            thread.start()

            def redirected(url, **opts):
                self.assertEqual(url, "ws://supervisor/core/websocket")
                return connect(f"ws://127.0.0.1:{port}/core/websocket", **opts)

            with patch("websockets.sync.client.connect", redirected):
                snap = scan(Home("fake-token", {"required_dashboards": ["demo-guide"]}))
            listener.shutdown()
            thread.join(3)
        self.assertIn("config/entity_registry/list", requests)
        self.assertEqual(snap.summary["scripts"], 1)
        self.assertEqual(snap.summary["automations"], 1)
        self.assertEqual(snap.gaps, [])
