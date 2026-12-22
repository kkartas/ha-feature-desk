"use strict";
const $ = (id) => document.getElementById(id);
let inventory,
  data,
  active,
  tab = "Open",
  busy = false,
  pending;
const closed = ["Closed", "Disabled", "Done", "Rolled back"];
function el(tag, text = "", cls = "") {
  const x = document.createElement(tag);
  x.textContent = text;
  x.className = cls;
  return x;
}
function btn(label, click, cls = "") {
  const x = el("button", label, cls);
  x.onclick = click;
  return x;
}
const pill = (t) =>
  el(
    "span",
    t.state,
    "tag " +
      (["Done", "Installed", "Approval", "Design approved", "Design"].includes(
        t.state,
      )
        ? "ok"
        : ""),
  );
const meta = (t) => el("small", "#" + String(t.id).padStart(3, "0"));
function row(...nodes) {
  const x = el("div", "", "row");
  x.append(...nodes);
  return x;
}
async function request(body) {
  if (busy && !body) return;
  if (busy) {
    setTimeout(() => request(body), 300);
    return;
  }
  busy = true;
  if (body) {
    $("status").hidden = false;
    $("status").textContent =
      body.op === "scan"
        ? "Reading Home Assistant configuration…"
        : "Updating request…";
  }
  try {
    const response = await fetch("desk", {
      method: body ? "POST" : "GET",
      headers: {
        "X-Feature-Desk": "1",
        "Content-Type": "application/json",
      },
      body: JSON.stringify(body),
    });
    const result = await response.json();
    if (!response.ok) throw Error(result.error);
    if (body) {
      $("error").hidden = true;
      $("modal").close();
      if (body.op === "new") {
        tab = "Open";
        active = result.tickets[0]?.id;
      }
      const ticket = result.tickets.find((t) => t.id === body.id);
      if (ticket) tab = closed.includes(ticket.state) ? "History" : "Open";
    }
    if (body || JSON.stringify(result) !== JSON.stringify(data)) {
      data = result;
      render();
    }
  } catch (e) {
    $("error").textContent = e.message;
    $("error").hidden = false;
    if ($("modal").open) $("help").textContent = e.message;
  } finally {
    busy = false;
    $("status").hidden = true;
    $("submit").disabled = false;
  }
}
function promptFor(op, t) {
  pending = { op, id: t?.id, revision: t?.revision, key: t?.key };
  const form = $("form");
  form.reset();
  const labels = {
    new: "New request",
    ask: "Ask for details",
    reply: "Reply to question",
    close: "Close request",
    share: "Share summary",
  };
  $("heading").textContent = labels[op];
  $("titlelabel").hidden = op !== "new";
  form.elements.title.required = op === "new";
  $("label").textContent = {
    new: "What would you like?",
    ask: "Question",
    reply: "Your answer",
    close: "Reason for closing",
    share: "Message visible to the requester",
  }[op];
  form.elements.note.maxLength =
    op === "new" ? 1800 : op === "reply" ? 1000 : 500;
  form.elements.note.placeholder =
    op === "new"
      ? "When motion is detected after midnight, turn the hall light on at 15% until 6 AM."
      : "Write your message";
  $("submit").textContent = op === "new" ? "Submit request" : labels[op];
  $("help").textContent =
    op === "new"
      ? "The owner can allow automatic processing. Codex may receive your text and relevant home rules. Leave out private details and credentials."
      : "";
  if (op === "share") {
    form.elements.note.value =
      t.shared_summary || t.plan?.requester_summary || "";
    $("help").textContent =
      "Check every detail before sharing. Only this message will be added to the requester’s ticket. Keep device IDs and household rules private.";
  }
  $("modal").showModal();
}
$("form").onsubmit = (e) => {
  e.preventDefault();
  $("submit").disabled = true;
  request({
    ...pending,
    title: e.target.elements.title.value,
    note: e.target.elements.note.value,
    description: e.target.elements.note.value,
  });
};
$("cancel").onclick = () => $("modal").close();
$("create").onclick = () => promptFor("new");
$("account").onclick = () => {
  $("settings").hidden = !$("settings").hidden;
};
async function discover() {
  try {
    const response = await fetch("inventory", {
      headers: { "X-Feature-Desk": "1" },
    });
    const result = await response.json();
    if (!response.ok) throw Error(result.error);
    inventory = result;
    account();
  } catch (e) {
    $("error").textContent = e.message;
    $("error").hidden = false;
  }
}
function fold(title, content, open = false) {
  const box = el("details");
  box.open = open;
  box.append(
    el("summary", title),
    el(
      "pre",
      typeof content === "string" ? content : JSON.stringify(content, null, 2),
    ),
  );
  return box;
}
function coverage(c, full = false) {
  const panel = el("div", "", "context");
  panel.append(
    row(
      el("b", "Home Assistant context"),
      el(
        "span",
        c.gaps.length ? "Partial" : "Scanned",
        "tag " + (c.gaps.length ? "" : "ok"),
      ),
    ),
  );
  const metrics = el("div", "", "metrics");
  for (const [label, key] of [
    ["Automations", "automations"],
    ["Scripts", "scripts"],
    ["Scenes", "scenes"],
    ["Helpers", "helpers"],
    ["Views", "views"],
  ]) {
    const m = el("div");
    m.append(el("strong", c[key]), el("small", label));
    metrics.append(m);
  }
  panel.append(
    metrics,
    el("small", new Date(c.at * 1000).toLocaleString() + " · " + c.version),
  );
  if (c.gaps.length)
    panel.append(fold("Missing sources", c.gaps.join("\n"), true));
  if (c.related?.length)
    panel.append(
      fold("Related rules · " + c.related.length, c.related.join("\n")),
    );
  if (c.ui?.length)
    panel.append(fold("Affected views · " + c.ui.length, c.ui.join("\n")));
  if (c.controls?.length)
    panel.append(fold("Card layouts and actions", c.controls));
  if (c.guide?.length)
    panel.append(
      fold(
        "Household guidance",
        c.guide.map((x) => x.source + "\n" + x.excerpt).join("\n\n"),
      ),
    );
  if (c.abridged?.length)
    panel.append(fold("Condensed rules", c.abridged.join("\n")));
  if (c.dynamic.length)
    panel.append(
      fold(
        "Dynamic targets and blueprints · " + c.dynamic.length,
        c.dynamic.join("\n"),
      ),
    );
  if (c.disabled?.length) panel.append(fold("Disabled entities", c.disabled));
  if (full)
    panel.append(
      fold(
        "Dashboards and custom cards",
        [...c.dashboards, ...c.custom_cards, ...(c.resources || [])].join("\n"),
      ),
      fold("Home modes and eligible edits", {
        modes: c.modes,
        paths: c.eligible,
      }),
    );
  return panel;
}
function account() {
  $("account").textContent = data.owner ? "Owner settings" : "My account";
  const x = $("settings");
  x.replaceChildren(
    el("b", "Home Assistant user ID"),
    el("code", data.uid),
    el(
      "p",
      data.mapped
        ? "Mobile notifications configured."
        : "No phone linked. Track updates here.",
      "hint",
    ),
  );
  if (!data.owner) return;
  x.append(el("h3", "Codex · " + data.auth));
  if (data.code) {
    const link = el("a", "Open OpenAI device sign-in");
    link.href = "https://auth.openai.com/codex/device";
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    x.append(
      link,
      el("code", data.code),
      el("small", "Enter this private code only on the OpenAI sign-in page."),
    );
  } else if (data.auth === "Signed out")
    x.append(
      btn("Sign in with ChatGPT", () => request({ op: "login" }), "primary"),
    );
  else if (data.auth === "Connected")
    x.append(btn("Sign out", () => request({ op: "logout" })));
  x.append(
    el(
      "p",
      "Runs use your ChatGPT allowance and may use existing credits. No API key fallback.",
      "hint",
    ),
    el(
      "b",
      data.enabled
        ? "Deployment enabled · approval required"
        : "Preview only · deployment off",
    ),
    el(
      "p",
      data.entities.join(" · ") ||
        "Add allowed entities in the App configuration.",
      "hint",
    ),
  );
  x.append(
    el("h3", "Processing permissions"),
    el(
      "p",
      data.auto.length +
        " auto-approved account(s) · " +
        data.used +
        " of " +
        data.limit +
        " jobs used in 24 hours.",
      "hint",
    ),
    el(
      "p",
      "Automatic revisions per request · " +
        data.revision_limit +
        "\nEach revision counts toward the daily limit. Only correctable reviewer objections qualify.",
      "hint",
    ),
    el(
      "p",
      "Editable rules · " +
        (data.editable.join(", ") || "None selected") +
        "\nExcluded sensors · " +
        (data.excluded.join(", ") || "None"),
      "hint",
    ),
  );
  const tools = el("div", "", "actions");
  tools.append(
    btn("Scan home", () => request({ op: "scan" }), "primary"),
    btn("Find devices and phone actions", discover),
  );
  x.append(tools);
  if (data.coverage) x.append(coverage(data.coverage, true));
  if (inventory) {
    const choices = Object.entries(inventory.devices).map(
      ([id, v]) => v.type + " · " + id,
    );
    x.append(
      el(
        "p",
        "Copy only the IDs you want to share into the App configuration. This lookup stays in Home Assistant.",
        "hint",
      ),
      el(
        "pre",
        [...choices, ...inventory.actions].join("\n") ||
          "No supported devices available.",
      ),
    );
  }
}
function reviewPanel(detail, t) {
  const review = el("section", "", "context review-panel");
  const permissions = t.analysis?.permissions ?? t.permissions ?? [];
  if (t.review) {
    review.append(
      row(el("b", "Independent review"), el("small", "Owner only")),
    );
    if (!t.findings.some((f) => f.message === t.review.reason))
      review.append(el("p", t.review.reason));
  }
  for (const severity of ["blocking", "warning", "recommendation"]) {
    const group = t.findings.filter((f) => f.severity === severity);
    if (!group.length) continue;
    const block = el("div", "", "finding " + severity);
    block.append(
      el(
        "b",
        {
          blocking: "Blocking",
          warning: "Warning",
          recommendation: "Recommendation",
        }[severity],
      ),
    );
    for (const f of group) block.append(el("p", f.message));
    review.append(block);
  }
  if (permissions.length) {
    const box = el("details");
    box.open = true;
    box.append(
      el("summary", "Permission checks · " + permissions.length),
      el("small", "Suggestions only. Permissions are unchanged."),
    );
    for (const item of permissions) {
      const check = el("div", "", "permission");
      check.append(el("code", item.entity), el("p", item.message));
      box.append(check);
    }
    review.append(box);
  }
  if (t.diagnostics) {
    const d = t.diagnostics;
    const info = el("details");
    info.open = Boolean(d.error || d.stop);
    info.append(el("summary", "Owner diagnostics · attempt " + d.attempt));
    const metrics = el("div", "", "metrics");
    for (const [name, value] of [
      ["Stage", d.stage],
      ["Outcome", d.outcome],
      [
        "Proposal",
        d.proposal_seconds != null ? d.proposal_seconds + "s" : null,
      ],
      ["Review", d.review_seconds != null ? d.review_seconds + "s" : null],
      ["Missing sources", d.missing_sources],
      ["Revisions used", d.attempt - 1 + " / " + d.revision_limit],
      ["Home scan", d.scan_version],
    ]) {
      if (value == null) continue;
      const m = el("div");
      m.append(el("small", name), el("b", String(value)));
      metrics.append(m);
    }
    info.append(metrics);
    if (d.error || d.stop) info.append(el("p", d.error || d.stop, "issues"));
    review.append(info);
  }
  if (review.childElementCount) detail.append(review);
}
function requesterPanel(detail, t) {
  const box = el("section", "", "preview");
  box.append(
    el("b", data.owner ? "Requester view" : "Your update"),
    el("p", t.progress),
  );
  if (t.shared_summary)
    box.append(el("small", "Shared by owner"), el("p", t.shared_summary));
  if (
    data.owner &&
    t.uid !== data.uid &&
    ["Design", "Design approved", "Approval", "Approved"].includes(t.state)
  ) {
    if (t.plan?.requester_summary && !t.shared_summary) {
      const draft = el("div", "", "private-draft");
      draft.append(
        el("b", "Private draft · not shared"),
        el("p", t.plan.requester_summary),
      );
      box.append(draft);
    }
    box.append(
      btn(
        t.shared_summary ? "Edit shared summary" : "Review and share summary",
        () => promptFor("share", t),
      ),
    );
  }
  detail.append(box);
}
function render() {
  account();
  $("mode").hidden = !data.owner;
  $("mode").textContent = data.enabled
    ? "Live · owner approval required"
    : "Preview only · live deployment off";
  $("scope").textContent = data.owner ? "HOUSEHOLD" : "MY HOME";
  const groups = {
    Open: data.tickets.filter((t) => !closed.includes(t.state)),
    History: data.tickets.filter((t) => closed.includes(t.state)),
  };
  $("tabs").replaceChildren(
    ...Object.entries(groups).map(([name, items]) =>
      btn(
        name + "  ·  " + items.length,
        () => {
          tab = name;
          render();
        },
        tab === name ? "selected" : "",
      ),
    ),
  );
  const items = groups[tab],
    t = items.find((r) => r.id === active) || items[0],
    detail = $("detail");
  active = t?.id;
  $("list").hidden = !t;
  $("list").replaceChildren(
    ...items.map((r) => {
      const b = btn(
        "",
        () => {
          active = r.id;
          render();
        },
        "ticket " + (r === t ? "selected" : ""),
      );
      b.append(row(meta(r), pill(r)), el("span", r.title));
      return b;
    }),
  );
  detail.className = t ? "" : "empty";
  if (!t) {
    detail.innerHTML =
      '<svg viewBox="0 0 64 64" aria-hidden="true"><g fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><path d="M9 29 32 9l23 20v24H9Z" fill="var(--soft)"/><path d="M23 36h18m-9-9v18"/></g></svg>';
    detail.append(
      el("h2", tab === "Open" ? "No open requests" : "No past requests"),
      el(
        "p",
        tab === "Open"
          ? "Ask for a change to your home, like a motion-activated light or a reminder when a door stays open."
          : "Completed and closed requests will appear here.",
      ),
    );
    return;
  }
  detail.replaceChildren(
    row(meta(t), pill(t)),
    el("h2", t.title),
    el("p", t.description),
  );
  if (data.owner)
    detail.append(
      el(
        "small",
        t.uid === data.uid
          ? "Your request"
          : "Requester · " + t.uid.slice(0, 8),
      ),
    );
  requesterPanel(detail, t);
  if (data.owner && ["Design", "Design approved"].includes(t.state))
    detail.append(
      el(
        "p",
        t.state === "Design"
          ? "Design only · Approval records your decision. It cannot install a change."
          : "Design approved · No installation authorized.",
        "design-note",
      ),
    );
  if (t.analysis) {
    detail.append(el("h3", "Local check · no Codex usage"));
    if (t.analysis.changed)
      detail.append(
        el(
          "p",
          "The home has changed since review. A new review is required.",
          "issues",
        ),
      );
    if (t.analysis.conflicts.length)
      detail.append(el("p", t.analysis.conflicts.join("\n\n"), "issues"));
    detail.append(coverage(t.analysis.scan));
  }
  if (t.conflicts?.length) {
    const warnings = el("div", "", "issues");
    warnings.append(el("b", "Approval blocked"));
    warnings.append(
      el("p", "See the blocking findings in the independent review."),
    );
    detail.append(warnings);
  }
  if (t.state === "Recheck")
    detail.append(
      el("p", "Run a fresh review before approving this request.", "issues"),
    );
  if (t.plan) {
    const preview = el("div", "", "preview");
    preview.append(
      el(
        "b",
        ["clarify", "unsupported", "advisory"].includes(t.plan.kind)
          ? "Codex assessment"
          : "Proposed change",
      ),
      el("p", t.plan.summary),
    );
    detail.append(preview);
  }
  if (t.edit) {
    detail.append(el("h3", t.edit.resource));
    for (const c of t.edit.changes) {
      const diff = el("div", "", "diff");
      diff.append(
        el("small", c.path.join(" / ")),
        el("b", String(c.before) + " → " + String(c.after)),
      );
      detail.append(diff);
    }
  }
  if (t.tile)
    detail.append(fold("Dashboard patch · preview only", t.tile, true));
  if (t.config)
    detail.append(
      fold("Automation configuration", t.config, t.state === "Approval"),
    );
  if (data.owner) reviewPanel(detail, t);
  if (t.scan && !t.analysis) detail.append(coverage(t.scan));
  if (t.versions?.length)
    detail.append(
      fold("Previous revisions · " + t.versions.length, t.versions),
    );
  if (t.entity) detail.append(el("code", t.entity));
  const actions = el("div", "", "actions");
  function add(label, op, primary = false, warning = "") {
    actions.append(
      btn(
        label,
        () => {
          if (["ask", "close", "reply"].includes(op)) return promptFor(op, t);
          if (!warning || confirm(warning))
            request({ op, id: t.id, revision: t.revision, key: t.key });
        },
        primary ? "primary" : "",
      ),
    );
  }
  if (!t.uid || t.uid === data.uid) {
    if (t.state === "Clarify") add("Reply", "reply", true);
    if (t.state === "Installed")
      add(
        "Confirm it works",
        "confirm",
        true,
        "Have you tested the automation in your home?",
      );
  }
  if (data.owner) {
    add("Check existing rules", "analyze");
    if (t.state === "Design")
      add(
        "Approve design only",
        "approve_design",
        true,
        "Record design approval only? Nothing will be installed or shared.",
      );
    if (t.state === "Approval")
      add(
        "Approve proposal",
        "approve",
        true,
        "Record approval of this version without installing it?",
      );
    if (["Approval", "Approved"].includes(t.state) && data.enabled)
      add(
        "Approve and install",
        "deploy",
        false,
        "Install the exact reviewed changes now? A verification failure will trigger rollback.",
      );
    if (
      [
        "Submitted",
        "Clarify",
        "Paused",
        "Manual",
        "Review failed",
        "Conflict",
        "Approval",
        "Approved",
        "Recheck",
        "Design",
        "Design approved",
      ].includes(t.state)
    ) {
      if (
        data.auth === "Connected" &&
        (data.entities.length || data.editable.length)
      )
        add(
          t.plan ? "Revise with Codex" : "Send to Codex",
          "run",
          !t.plan,
          "Share this request, selected devices and relevant home rules and UI excerpts with Codex? Up to " +
            (1 + data.revision_limit) +
            " attempts, each using up to two CLI runs. Existing credits may be used.",
        );
      else
        actions.append(
          btn(
            "Set up Codex",
            () => {
              $("settings").hidden = false;
              $("settings").scrollIntoView();
            },
            "primary",
          ),
        );
      add("Ask a question", "ask");
      add("Close", "close");
    }
    if (t.state === "Inspect") add("Recheck installation", "check");
    if (data.enabled && t.applied && ["Installed", "Done"].includes(t.state))
      add(
        "Roll back",
        "undo",
        false,
        "Revert this exact change? A new automation will be removed. An edited rule will return to its previous definition.",
      );
    if (
      data.enabled &&
      t.config &&
      !t.edit &&
      ["Inspect", "Done", "Installed"].includes(t.state)
    )
      add(
        "Disable automation",
        "disable",
        false,
        "Turn off this automation? Its configuration will remain in Home Assistant.",
      );
  }
  detail.append(actions);
  if (t.owner_delivery)
    detail.append(el("small", "Approval notice · " + t.owner_delivery));
  if (t.delivery)
    detail.append(el("p", "Last mobile update · " + t.delivery, "hint"));
  detail.append(el("h3", "Activity", "activity"));
  for (const event of [...t.history].reverse()) {
    const x = el("div", "", "event");
    x.append(
      el("b", event.state + " · " + event.who),
      el("time", new Date(event.at * 1000).toLocaleString()),
    );
    if (event.note) x.append(el("p", event.note));
    detail.append(x);
  }
}
request();
setInterval(() => {
  if (!document.hidden && !$("modal").open) request();
}, 4000);
