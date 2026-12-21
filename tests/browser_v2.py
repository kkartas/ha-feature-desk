"""UI regression for owner-only local context, previews and approval without deployment."""

import os
import tempfile
import threading
from pathlib import Path

from desk import Desk
from playwright.sync_api import sync_playwright
from server import Handler, ThreadingHTTPServer
from test_desk import PLAN_LIGHT
from test_v2 import EDIT, OWNER, USER, FakeAgent, House


class Local(Handler):
    def handle(self):
        assert self.client_address[0] == "127.0.0.1"
        self.client_address = ("172.30.32.2", self.client_address[1])
        super().handle()


with (
    tempfile.TemporaryDirectory() as tmp,
    ThreadingHTTPServer(("127.0.0.1", 0), Local) as http,
):
    home = House()
    home.auto = {USER}
    home.phones = {}
    agent = FakeAgent()
    agent.plan = dict(
        PLAN_LIGHT, summary="Turn on the hall light at 30% from 10 PM to 5 AM."
    )
    http.desk = desk = Desk(Path(tmp) / "demo.db", OWNER, home, agent, False)
    desk.action(
        USER,
        {
            "op": "new",
            "title": "Hallway night lighting",
            "description": "Between 10 PM and 5 AM, turn the hall lights on at 30% when motion is detected.",
        },
    )
    desk.process()
    desk.action(
        OWNER,
        {
            "op": "new",
            "title": "Adjust the existing night profile",
            "description": "Change the night lighting level from 20% to 15%. Keep the existing time window and white balance.",
        },
    )
    threading.Thread(target=http.serve_forever, daemon=True).start()
    with sync_playwright() as pw:
        browser = pw.chromium.launch(
            executable_path="/usr/bin/chromium", args=["--no-sandbox"]
        )
        page = browser.new_page(
            extra_http_headers={"X-Remote-User-Id": OWNER},
            viewport={"width": 1140, "height": 920},
        )
        page.set_default_timeout(5000)
        page.on("dialog", lambda dialog: dialog.accept())
        page.goto("http://127.0.0.1:" + str(http.server_port) + "/")

        def click(name):
            page.get_by_role("button", name=name, exact=True).click()

        click("Owner settings")
        click("Scan home")
        page.locator("#settings .metrics").wait_for()
        click("Owner settings")
        page.locator(".ticket").filter(has_text="Hallway night lighting").click()
        page.get_by_text("Approval blocked").wait_for()
        assert not page.get_by_text("Approve proposal").count()
        artifacts = Path(os.environ.get("DESK_PREVIEWS", tmp))
        page.screenshot(path=str(artifacts / "Conflict-review.png"))
        click("Check existing rules")
        page.get_by_text("Local check · no Codex usage").wait_for()
        assert len(agent.calls) == 2
        page.locator(".ticket").filter(has_text="Adjust the existing").click()
        click("Send to Codex")
        page.locator("#detail .tag").filter(has_text="Queued").wait_for()
        agent.plan = dict(
            EDIT,
            summary="Raise the brightness in the existing lighting script. Keep the 3000 K white setting.",
        )
        desk.process()
        page.reload()
        page.get_by_text("20 → 15").wait_for()
        page.set_viewport_size({"width": 390, "height": 890})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert not page.get_by_text("Approve and install").count()
        page.screenshot(path=str(artifacts / "Mobile-review.png"), full_page=True)
        click("Approve proposal")
        page.locator("#detail .tag").filter(has_text="Approved").wait_for()
        assert not home.posts
        browser.close()
    http.shutdown()
    print("Preview approval, conflict, local context and mobile UI passed.")
