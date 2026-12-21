"""Serialized Codex jobs, versioned decisions and reversible Home Assistant changes."""

import json
import secrets
import sqlite3
import threading
import time

from changes import build_edit, describe_for_model, edit_body, tile, undo, verify_edit
from home import Problem, compile_plan
from knowledge import digest

EDITABLE = {
    "Submitted",
    "Clarify",
    "Manual",
    "Paused",
    "Review failed",
    "Conflict",
    "Approval",
    "Approved",
    "Recheck",
    "Design",
}
CLOSED = {"Done", "Closed", "Disabled", "Rolled back"}
PROPOSAL = (
    "config",
    "edit",
    "tile",
    "plan",
    "scan",
    "review",
    "conflicts",
    "fingerprint",
    "owner_delivery",
)
RUNNING = {"Queued", "Designing", "Reviewing"}


def clean(value, maxlen):
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= maxlen:
        raise Problem(f"Enter between 1 and {maxlen} characters.")
    return value.strip()


def safe(exc):
    return (
        str(exc)
        if isinstance(exc, Problem)
        else "Operation could not be verified. Inspect the app and Home Assistant."
    )


class Desk:
    def __init__(self, path, owner, home, agent, enabled=False):
        self.home, self.agent, self.owner, self.enabled = (
            home,
            agent,
            owner,
            enabled is True,
        )
        self.lock = threading.RLock()
        self.writer = threading.Lock()
        self.worker = threading.Lock()
        self.scanner = threading.Lock()
        self.latest = None
        self.reports = {}
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS tickets(id INTEGER PRIMARY KEY,doc TEXT)"
        )
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS versions(ticket INTEGER,revision INTEGER,details TEXT,PRIMARY KEY(ticket,revision))"
        )
        self.db.execute("CREATE TABLE IF NOT EXISTS jobs(at INTEGER,uid TEXT)")
        for t in self.rows():
            if t["state"] in RUNNING:
                self.save(t, "Paused", "Restarted. Owner can resubmit to Codex.")
            elif t["state"] in ("Deploying", "Checking", "Disabling", "Reverting"):
                self.save(
                    t,
                    "Inspect",
                    "Interrupted. Check the actual configuration before any action.",
                )
            elif t["state"] in ("Approval", "Approved") and not t.get("fingerprint"):
                self.archive(t)
                self.save(
                    t,
                    "Recheck",
                    "Earlier review lacked a home scan. Run again before approval.",
                )

    def rows(self):
        return [
            json.loads(x[0])
            for x in self.db.execute("SELECT doc FROM tickets ORDER BY id DESC")
        ]

    def save(self, t, state, note="", who="System"):
        with self.lock, self.db:
            self.reports.pop((t["id"], t["revision"]), None)
            t["state"] = state
            t["revision"] += 1
            t["history"].append(
                {"state": state, "note": note, "who": who, "at": int(time.time())}
            )
            self.db.execute(
                "UPDATE tickets SET doc=? WHERE id=?", (json.dumps(t), t["id"])
            )

    def archive(self, t):
        if not t.get("plan") and not t.get("config"):
            return
        snapshot = {
            k: t[k] for k in (*PROPOSAL, "revision", "state") if k in t and k != "scan"
        }
        snapshot["at"] = int(time.time())
        self.db.execute(
            "INSERT OR IGNORE INTO versions VALUES (?,?,?)",
            (t["id"], t["revision"], json.dumps(snapshot)),
        )
        for k in PROPOSAL:
            t.pop(k, None)

    def usage(self):
        return self.db.execute(
            "SELECT COUNT(*) FROM jobs WHERE at>?", (int(time.time()) - 86400,)
        ).fetchone()[0]

    def view(self, uid):
        admin = uid == self.owner
        with self.lock:
            out = []
            for t in self.rows():
                if admin:
                    t["versions"] = [
                        json.loads(r[0])
                        for r in self.db.execute(
                            "SELECT details FROM versions WHERE ticket=? ORDER BY revision DESC",
                            (t["id"],),
                        )
                    ]
                    if (t["id"], t["revision"]) in self.reports:
                        t["analysis"] = self.reports[t["id"], t["revision"]]
                    out.append(t)
                elif uid == t["uid"]:
                    # Private context, config and reviewer comments never flow to a requester.
                    item = {
                        k: t[k]
                        for k in (
                            "id",
                            "title",
                            "description",
                            "state",
                            "revision",
                            "history",
                            "delivery",
                        )
                        if k in t
                    }
                    for h in item["history"]:
                        if h["who"] in ("Codex", "Reviewer") or h["state"] in (
                            "Paused",
                            "Inspect",
                            "Conflict",
                            "Recheck",
                        ):
                            h["note"] = (
                                "Awaiting owner review."
                                if h["state"] == "Clarify"
                                else ""
                            )
                    out.append(item)
            data = {
                "tickets": out,
                "owner": admin,
                "uid": uid,
                "mapped": uid in self.home.phones,
            }
            if admin:
                data.update(
                    auth=self.agent.status,
                    code=self.agent.code,
                    enabled=self.enabled,
                    entities=sorted(self.home.entities),
                    auto=sorted(self.home.auto),
                    limit=self.home.limit,
                    used=self.usage(),
                    editable=sorted(self.home.editable),
                    excluded=sorted(self.home.excluded),
                    coverage=self.latest,
                )
            return data

    def scan(self):
        with self.scanner:
            result = self.home.scan()
        self.latest = result.summary
        return result

    def enqueue(self, t, auto=False):
        if self.agent.status != "Connected":
            raise Problem("Connect ChatGPT first.")
        if self.usage() >= self.home.limit:
            raise Problem("Local 24-hour job cap reached. Retry later.")
        if not self.home.entities and not self.home.editable:
            raise Problem("Configure allowed entities first.")
        self.archive(t)
        self.db.execute("INSERT INTO jobs VALUES (?,?)", (int(time.time()), t["uid"]))
        self.save(
            t,
            "Queued",
            "Automatic processing permitted."
            if auto
            else "Approved for Codex processing.",
            "System" if auto else "Owner",
        )

    def submitted(self, t, note=""):
        self.save(t, "Submitted", note, "Requester")
        if t["uid"] in self.home.auto:
            try:
                self.enqueue(t, True)
            except Problem as exc:
                self.save(t, "Paused", str(exc))
        else:
            self.notice(t, "A request is ready for processing approval.", owner=True)

    def action(self, uid, body):
        admin = uid == self.owner
        op = body.get("op")
        if admin and op == "scan":
            self.scan()
            return
        if admin and op == "analyze":
            with self.lock:
                ticket = next(
                    (x for x in self.rows() if x["id"] == body.get("id")), None
                )
                if not ticket or ticket["revision"] != body.get("revision"):
                    raise Problem("Ticket changed. Refresh first.")
                old = self.db.execute(
                    "SELECT details FROM versions WHERE ticket=? ORDER BY revision DESC LIMIT 1",
                    (ticket["id"],),
                ).fetchone()
            plan = ticket.get("plan") or (
                json.loads(old[0]).get("plan") if old else None
            )
            scan = self.scan()
            context = scan.focus(
                ticket, [plan.get("light", ""), plan.get("sensor", "")] if plan else []
            )
            analysis = {
                "scan": scan.report(context),
                "conflicts": scan.conflicts(plan) if plan else [],
                "changed": bool(
                    ticket.get("fingerprint")
                    and ticket["fingerprint"] != self.signature(scan, ticket)
                ),
            }
            with self.lock:
                self.reports[ticket["id"], ticket["revision"]] = analysis
            return
        with self.lock:
            if admin and op in ("login", "logout"):
                self.agent.authenticate(op == "logout")
                return
            if op == "new":
                title = clean(body.get("title"), 90)
                desc = clean(body.get("description"), 1800)
                if (
                    sum(
                        t["uid"] == uid and t["state"] not in CLOSED
                        for t in self.rows()
                    )
                    >= 20
                ):
                    raise Problem("You have 20 open requests.")
                with self.db:
                    tid = self.db.execute(
                        "INSERT INTO tickets DEFAULT VALUES"
                    ).lastrowid
                    self.submitted(
                        {
                            "id": tid,
                            "uid": uid,
                            "title": title,
                            "description": desc,
                            "key": "feature_desk_" + secrets.token_hex(16),
                            "history": [],
                            "revision": 0,
                        }
                    )
                return
            t = next(
                (
                    x
                    for x in self.rows()
                    if x["id"] == body.get("id") and (admin or uid == x["uid"])
                ),
                None,
            )
            if not t or t["revision"] != body.get("revision"):
                raise Problem("Ticket unavailable or updated. Refresh and retry.")
            state = t["state"]
            if state == "Clarify" and op == "reply" and uid == t["uid"]:
                return self.submitted(t, clean(body.get("note"), 1000))
            if state == "Installed" and op == "confirm" and uid == t["uid"]:
                self.save(t, "Done", "Confirmed working.", "Requester")
                self.notice(t, "Done. Thank you for confirming the automation works.")
                return
            if not admin:
                raise Problem("This action requires the owner.")
            if state in EDITABLE:
                if op in ("ask", "close"):
                    self.save(
                        t,
                        "Clarify" if op == "ask" else "Closed",
                        clean(body.get("note"), 500),
                        "Owner",
                    )
                    self.notice(
                        t,
                        "Please answer a question in Feature Desk."
                        if op == "ask"
                        else "Request closed. See Feature Desk for details.",
                    )
                    return
                if op == "run":
                    return self.enqueue(t)
            if op in ("approve", "deploy") and state in ("Approval", "Approved"):
                if (
                    not t.get("fingerprint")
                    or not t.get("review", {}).get("accepted")
                    or t.get("conflicts")
                    or not (t.get("config") or t.get("edit"))
                ):
                    raise Problem("A fresh review is required.")
                if body.get("key") != t["key"]:
                    raise Problem("Review the current revision first.")
                if op == "deploy" and not self.enabled:
                    raise Problem("Live deployment is disabled.")
                if op == "approve" and state != "Approval":
                    raise Problem("Already approved.")
                self.save(
                    t,
                    "Checking",
                    "Checking the reviewed version against the current home.",
                    "Owner",
                )
            elif op == "check" and state == "Inspect":
                self.save(t, "Checking", who="Owner")
            elif (
                op == "undo"
                and state in ("Installed", "Done")
                and self.enabled
                and t.get("applied")
            ):
                self.save(t, "Reverting", "Requested rollback.", "Owner")
            elif (
                op == "disable"
                and state in ("Installed", "Done", "Inspect")
                and self.enabled
                and t.get("config")
                and not t.get("edit")
            ):
                self.save(t, "Disabling", "Requested deactivation.", "Owner")
            else:
                raise Problem("Action not allowed in this state.")
        with self.writer:
            self.perform(t, op)

    def perform(self, t, op):
        edit = t.get("edit")
        attempted = False
        try:
            if op == "undo":
                undo(self.home, t)
                self.save(
                    t, "Rolled back", "Verified the previous configuration.", "Owner"
                )
                self.notice(t, "The change was rolled back.")
                return
            if op == "disable":
                self.home.disable(t)
                self.save(t, "Disabled", "Verified the automation is off.")
                self.notice(t, "Your automation was disabled.")
                return
            if op in ("approve", "deploy"):
                scan = self.scan()
                if self.signature(scan, t) != t["fingerprint"] or scan.conflicts(
                    t["plan"]
                ):
                    self.save(
                        t,
                        "Recheck",
                        "Home settings or rules changed. Run a fresh review.",
                    )
                    return
                if edit:
                    payload = edit_body(self.home, edit)
                else:
                    payload = compile_plan(
                        t, t["plan"], scan.inventory, self.home.phones.get(t["uid"])
                    )
                    if payload != t["config"]:
                        raise Problem("Configuration changed.")
                if op == "approve":
                    self.save(
                        t,
                        "Approved",
                        "Owner approved this revision. No live changes.",
                        "Owner",
                    )
                    self.notice(
                        t, "Your proposal was approved. Installation is pending."
                    )
                    return
                if not self.enabled:
                    raise Problem("Preview only.")
                if not edit and self.home.config(t) is not None:
                    self.save(
                        t,
                        "Inspect",
                        "Automation ID already exists. No overwrite attempted.",
                    )
                    return
                self.save(
                    t, "Deploying", "Owner approved this exact revision.", "Owner"
                )
                attempted = True
                self.home.request(
                    edit["path"] if edit else "config/automation/config/" + t["key"],
                    payload,
                )
            t["entity"] = verify_edit(self.home, edit) if edit else self.home.verify(t)
            t["applied"] = True
            self.save(
                t, "Installed", "Loaded in Home Assistant. Please test and confirm."
            )
            self.notice(t, "Installed and verified. Test and confirm in Feature Desk.")
        except Exception as exc:  # noqa: BLE001 - handle ambiguous writes conservatively
            if attempted and self.enabled:
                try:
                    undo(self.home, t)
                except Exception:  # noqa: BLE001 - never repeat an uncertain write
                    self.save(
                        t,
                        "Inspect",
                        safe(exc) + " Rollback could not be verified. Check manually.",
                    )
                else:
                    self.save(
                        t,
                        "Rolled back",
                        safe(exc) + " Previous configuration restored.",
                    )
                    self.notice(t, "Verification failed. The change was rolled back.")
                self.notice(
                    t, "Deployment needs review. Check Feature Desk.", owner=True
                )
            else:
                self.save(
                    t,
                    "Inspect" if op in ("undo", "disable", "check") else "Recheck",
                    safe(exc),
                )

    def notice(self, t, message, owner=False):
        try:
            result = (
                self.home.review_notice(t, message)
                if owner
                else self.home.notify(t, message)
            )
        except Exception:  # noqa: BLE001 - delivery is separate from transaction success
            result = "Notification failed"
        with self.lock, self.db:
            current = json.loads(
                self.db.execute(
                    "SELECT doc FROM tickets WHERE id=?", (t["id"],)
                ).fetchone()[0]
            )
            if current["revision"] == t["revision"]:
                current["owner_delivery" if owner else "delivery"] = result
                self.db.execute(
                    "UPDATE tickets SET doc=? WHERE id=?",
                    (json.dumps(current), t["id"]),
                )

    def signature(self, scan, t):
        return digest(
            [
                scan.fingerprint,
                self.home.household_rules,
                sorted(self.home.excluded),
                self.home.phones.get(t["uid"]),
                t["plan"],
                t.get("edit"),
                t.get("config"),
            ]
        )

    def process(self):
        with self.worker:
            with self.lock:
                t = next(
                    (x for x in reversed(self.rows()) if x["state"] == "Queued"), None
                )
                if not t:
                    return
                self.save(t, "Designing")
            try:
                self.design(t)
            except Exception as exc:  # noqa: BLE001 - leave a recoverable ticket
                self.save(t, "Paused", safe(exc))
                self.notice(t, "Processing paused. Check the request.", owner=True)

    def design(self, t):
        scan = self.scan()
        phone = self.home.phones.get(t["uid"])
        if not scan.inventory and not scan.options:
            raise Problem("No accessible allowed devices or rules.")
        context = {
            "title": t["title"],
            "request": t["description"],
            "devices": scan.inventory,
            "phone": bool(phone),
            "discussion": [
                h["note"]
                for h in t["history"]
                if h["state"] in ("Clarify", "Submitted") and h["note"]
            ][-10:],
            "home": scan.focus(t),
            "excluded_sensors": sorted(self.home.excluded),
        }
        t["scan"] = scan.report(context["home"])
        plan = self.agent.generate(context)
        t["plan"] = plan
        kind = plan["kind"]
        if kind in ("clarify", "unsupported"):
            # Never relay untrusted model text from a privileged scan to another user.
            state = (
                "Clarify" if kind == "clarify" and t["uid"] == self.owner else "Manual"
            )
            self.save(t, state, plan["summary"], "Codex")
            self.notice(t, "Review the suggested question or guidance.", owner=True)
            return
        extra = {plan.get("light", ""), plan.get("sensor", "")} - {""}
        t["conflicts"] = scan.conflicts(plan)
        if kind == "edit":
            t["edit"] = build_edit(scan, plan)
            extra.add(t["edit"]["resource"])
        elif kind == "dashboard_tile":
            t["tile"] = tile(scan, plan)
        elif kind != "advisory":
            t["config"] = compile_plan(t, plan, scan.inventory, phone)
        context["home"] = scan.focus(t, extra)
        t["scan"] = scan.report(context["home"])
        t["fingerprint"] = self.signature(scan, t)
        self.save(t, "Reviewing", plan["summary"], "Codex")
        check = self.agent.generate(
            dict(
                context, proposal=describe_for_model(t, phone), conflicts=t["conflicts"]
            ),
            review=True,
        )
        t["review"] = check
        state = (
            "Conflict"
            if t["conflicts"]
            else "Review failed"
            if not check["accepted"]
            else "Design"
            if kind in ("advisory", "dashboard_tile")
            else "Approval"
        )
        self.save(t, state, check["reason"], "Reviewer")
        self.notice(
            t,
            "Proposal ready for approval."
            if state == "Approval"
            else "Review complete. Check the findings.",
            owner=True,
        )

    def run(self):
        while True:
            self.process()
            time.sleep(2)
