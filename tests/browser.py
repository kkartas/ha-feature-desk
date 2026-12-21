"""Simulate authenticated Ingress on loopback with two browser contexts and fake APIs."""

import tempfile
import threading
from pathlib import Path

from desk import Desk
from playwright.sync_api import sync_playwright
from server import Handler, ThreadingHTTPServer
from test_desk import OWNER, PLAN_DOOR, USER, FakeAgent, FakeHome


class IngressStub(Handler):
    def handle(self):
        assert self.client_address[0] == "127.0.0.1"
        self.client_address = ("172.30.32.2", self.client_address[1])
        super().handle()


with (
    tempfile.TemporaryDirectory() as tmp,
    ThreadingHTTPServer(("127.0.0.1", 0), IngressStub) as http,
):
    http.desk = Desk(Path(tmp) / "demo.db", OWNER, FakeHome(), FakeAgent(), True)
    base = "http://127.0.0.1:" + str(http.server_port) + "/"
    threading.Thread(target=http.serve_forever, daemon=True).start()
    with sync_playwright() as pw:
        browser = pw.chromium.launch(
            executable_path="/usr/bin/chromium", args=["--no-sandbox"]
        )
        errors = []
        user, owner = [
            browser.new_page(
                extra_http_headers={"X-Remote-User-Id": uid},
                viewport={"width": w, "height": 900},
            )
            for uid, w in ((USER, 390), (OWNER, 1200))
        ]
        for page in [user, owner]:
            page.set_default_timeout(4000)
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on("dialog", lambda dialog: dialog.accept())
            page.goto(base)
            page.get_by_text("No open requests").wait_for()

        def click(page, label):
            page.get_by_role("button", name=label, exact=True).click()

        def submit(name, desc):
            click(user, "＋ New request")
            user.locator("input").fill(name)
            user.locator("textarea").fill(desc)
            click(user, "Submit request")
            user.locator("#detail h2").get_by_text(name).wait_for()

        assert (
            user.request.get(base + "inventory", headers={"X-Feature-Desk": "1"}).status
            == 404
        )
        click(owner, "Owner settings")
        click(owner, "Find devices and phone actions")
        owner.locator("#settings pre").get_by_text("notify.mobile_app_guest").wait_for()
        click(owner, "Owner settings")
        submit(
            "Front door reminder",
            "Let me know if the front door stays open for five minutes.",
        )
        http.desk.agent.plan = PLAN_DOOR
        owner.reload()
        click(owner, "Send to Codex")
        owner.locator("#detail .tag").get_by_text("Queued").wait_for()
        http.desk.process()
        owner.reload()
        click(owner, "Approve and install")
        owner.locator("#detail .tag").get_by_text("Installed").wait_for()
        user.reload()
        click(user, "Confirm it works")
        user.locator("#detail .tag").get_by_text("Done").wait_for()
        submit("Porch lights at sunset", "Can we dim the porch lights every evening?")
        submit(
            "Hallway night lighting",
            "When the hall sensor detects motion between 10 PM and 5 AM, turn the hall light on at 30%.",
        )
        owner.reload()
        click(owner, "Send to Codex")
        owner.locator("#detail .tag").get_by_text("Queued").wait_for()
        from test_desk import PLAN_LIGHT

        http.desk.agent.plan = PLAN_LIGHT
        http.desk.process()
        for page, name in [(owner, "owner"), (user, "requester")]:
            page.reload()
            page.locator("#detail .tag").get_by_text("Approval").wait_for()
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            page.screenshot(path=str(Path(tmp) / (name + ".png")), full_page=True)
        assert not user.locator("pre").count()
        assert owner.locator("#detail pre").count()
        click(owner, "Ask a question")
        owner.locator("textarea").fill("Is the hallway sensor correct?")
        owner.locator("#submit").click()
        owner.locator("#detail .tag").get_by_text("Clarify").wait_for()
        user.reload()
        click(user, "Reply")
        user.locator("textarea").fill("Yes <script>alert(1)</script>")
        user.locator("#submit").click()
        user.locator("#detail .tag").get_by_text("Submitted").wait_for()
        assert not user.locator("#detail script").count()
        assert not errors, errors
        browser.close()
    http.shutdown()
    print("Browser workflow passed for requester and owner.")
