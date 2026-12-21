"""Home Assistant Ingress only. Do not expose this port on the host."""

import json
import os
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from agent import Codex
from desk import Desk
from home import Home, Problem

STATIC = Path(__file__).parent / "static"
FILES = {
    "/": ("index.html", "text/html"),
    "/app.js": ("app.js", "text/javascript"),
    "/style.css": ("style.css", "text/css"),
}


def identity(peer, headers):
    ids = headers.get_all("X-Remote-User-Id") or []
    if (
        peer != "172.30.32.2"
        or len(ids) != 1
        or not re.fullmatch("[a-f0-9]{32}", ids[0])
    ):
        raise Problem("Open through authenticated Home Assistant Ingress.")
    return ids[0]


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send(self, payload, kind="application/json", status=200):
        if not isinstance(payload, bytes):
            payload = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", kind + "; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; base-uri 'none'; object-src 'none'; form-action 'none'",
        )
        self.end_headers()
        self.wfile.write(payload)

    def serve(self, write):
        try:
            uid = identity(self.client_address[0], self.headers)
            path = self.path.partition("?")[0]
            if not write and path in FILES:
                name, kind = FILES[path]
                return self.send((STATIC / name).read_bytes(), kind)
            if (
                path == "/inventory"
                and not write
                and uid == self.server.desk.owner
                and self.headers.get("X-Feature-Desk") == "1"
            ):
                return self.send(self.server.desk.home.discover())
            if path != "/desk":
                return self.send({}, status=404)
            if self.headers.get("X-Feature-Desk") != "1":
                raise Problem("Missing request header.")
            if write:
                n = int(self.headers.get("Content-Length", "0"))
                if (
                    not 0 < n <= 12000
                    or self.headers.get_content_type() != "application/json"
                ):
                    raise Problem("Expected a small JSON request.")
                body = json.loads(self.rfile.read(n))
                if not isinstance(body, dict):
                    raise Problem("Invalid request.")
                self.server.desk.action(uid, body)
            self.send(self.server.desk.view(uid))
        except Problem as exc:
            self.send({"error": str(exc)}, status=403)
        except (ValueError, KeyError, TypeError, RecursionError):
            self.send({"error": "Invalid request."}, status=400)
        except Exception:  # noqa: BLE001 - do not expose credentials or internals in HTTP errors
            self.send(
                {"error": "Service unavailable. Check the App and refresh."}, status=503
            )

    def do_GET(self):
        self.serve(False)

    def do_POST(self):
        self.serve(True)


def preview_diagnostics(desk):
    """Check readiness once on startup. Only aggregate values go to app logs."""
    if desk.enabled or not desk.owner:
        return
    print(
        "Feature Desk preview check: deployment=off signed_in="
        + ("yes" if desk.agent.status == "Connected" else "no")
    )
    try:
        summary = desk.scan().summary
        counts = {
            k: summary[k]
            for k in (
                "entities",
                "areas",
                "automations",
                "scripts",
                "scenes",
                "helpers",
                "views",
                "guide_blocks",
            )
        }
        for k in (
            "dashboards",
            "custom_cards",
            "gaps",
            "dynamic",
            "disabled",
            "eligible",
        ):
            counts[k] = len(summary[k])
        print(
            "Feature Desk local scan: "
            + " ".join(f"{k}={int(v)}" for k, v in counts.items())
        )
    except Exception as exc:  # noqa: BLE001 - prevent private API data leaking from a background task
        # Never log exception text, API payloads, entity names or credentials.
        cause = exc.__cause__ or exc
        print(
            "Feature Desk local scan incomplete ("
            + type(cause).__name__
            + "). Retry Scan home in Owner settings."
        )


if __name__ == "__main__":
    os.umask(0o077)
    data = Path("/data")
    options = json.loads((data / "options.json").read_text())
    owner = options.get("owner_id", "")
    if owner and not re.fullmatch("[a-f0-9]{32}", owner):
        raise SystemExit("Set owner_id to your 32-character Home Assistant user ID.")
    # The unprivileged CLI can traverse /data to its own directory only.
    data.chmod(0o711)
    (data / "options.json").chmod(0o600)
    home = Home(os.environ.pop("SUPERVISOR_TOKEN"), options)
    agent = Codex(data / "codex")
    server = ThreadingHTTPServer(("0.0.0.0", 8099), Handler)
    server.desk = Desk(
        data / "tickets.db", owner, home, agent, options["enable_deployment"] is True
    )
    threading.Thread(target=server.desk.run, daemon=True).start()
    print("Feature Desk ready through Home Assistant Ingress.")
    threading.Thread(
        target=preview_diagnostics, args=(server.desk,), daemon=True
    ).start()
    server.serve_forever()
