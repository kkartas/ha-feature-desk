# HA Feature Desk 0.2.4

Feature Desk lets household members request Home Assistant changes. The owner can check current rules locally, send selected context to Codex for a proposal and a separate review, and record approval. **Keep `enable_deployment` false.** Preview approvals leave your automations, scripts and dashboards alone. Configured mobile notifications can still be sent.

## First review

1. Set the owner ID, save the app options and restart the app. Open **Owner settings** and confirm **Preview only · deployment off**.
2. Select **Scan home**. Examine missing sources and dynamic rules. Set required dashboard paths and excluded sensors to match your own household.
3. Choose allowed devices using **Find devices and phone actions**. Save the IDs in app configuration and restart Feature Desk.
4. Submit a request and use **Check existing rules** to inspect related controls and logic locally.
5. Once signed in, choose **Send to Codex** when comfortable sharing selected home details. A clean result can reach **Approval**. **Approve proposal** checks the home again and records the reviewed revision. An approved ticket still awaits installation.

## Configuration

Use **Settings → Apps → HA Feature Desk → Configuration**. Preserve your existing owner ID and options. Save and restart only Feature Desk after changing options.

| Option | Meaning |
| --- | --- |
| `owner_id` | One trusted owner's full 32-character Home Assistant user ID. Find it in My account or Owner settings. Sign out of Codex before changing owners. |
| `entities` | Allowed targets for new proposals. List exact light and binary sensor IDs. The scan can read related rules and controls outside this list. |
| `editable` | Explicit automation or script entity IDs. Empty by default. |
| `excluded_sensors` | Blocked sensors. |
| `required_dashboards` | Required URL paths. Include dashboards containing important operating rules. If a dashboard is renamed, verify the new path here. |
| `household_rules` | Up to 2,500 characters of additional guidance for both Codex steps. Keep secrets out. Plain text guidance requires human review. |
| `auto_users` | Full user IDs permitted to queue proposals automatically on submission or clarification. Empty by default, including for the owner. Everyone else needs owner initiation. |
| `daily_limit` | Rolling 24-hour limit across all accounts. Each initial attempt, manual retry and automatic revision counts once. Default 4, range 0–40. Zero stops new jobs. Each attempt can use two CLI runs. |
| `revision_limit` | Maximum automatic corrections per submission or manual retry. Default 1. Set 0 to disable or 2 for up to two corrections. Changes require an app restart. |
| `phones` | One verified Companion App action per user ID. Include the owner for review alerts and each requester for status updates. Empty keeps notifications in the desk. |
| `enable_deployment` | Keep false for this release's preview workflow. The server blocks installation, rollback and disabling automations in preview. |

For a fresh install, set the owner first. Then use **Owner settings → Find devices and phone actions**. Use **Sign in with ChatGPT** and enter a code you initiated only on [OpenAI's device sign-in page](https://auth.openai.com/codex/device). Never share this code. An in-place upgrade normally preserves sign-in. Reconnect if the status says **Signed out**.

Example partial options for a fictional room follow. Preserve your existing owner ID and other settings.

```yaml
entities:
  - binary_sensor.studio_presence
  - light.studio
excluded_sensors: []
editable: []
required_dashboards: []
auto_users: []
daily_limit: 4
revision_limit: 1
phones: []
enable_deployment: false
```

For mobile alerts, replace the example values below with the actual account ID and matching action. Confirm recipients before saving. The **Review request** button opens Feature Desk through authenticated Home Assistant Ingress. Select the numbered ticket to review it. The button grants no approval authority. A successful call indicates Home Assistant accepted the message. Delivery depends on the phone and Companion App settings.

```yaml
phones:
  - user_id: "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    action: notify.mobile_app_example
```

## Reviewing a request

- The technical assessment and independent review are **owner only**. A design may refer to a device outside the allowlist when explaining a prerequisite. **Permission checks** show known references from the proposal and flag exclusions and unavailable devices. Verify any proposed change separately. The app never adds devices or grants edit rights.
- **Blocking** findings prevent approval. **Warnings** flag risks or implementation prerequisites. **Recommendations** are optional improvements. A local conflict or missing required source blocks approval even if the reviewer accepts the proposal.
- **Approve design only** records the owner’s decision after a fresh scan. Design approval cannot install a change, even if deployment is later enabled. A future implementation needs a separate reviewed proposal.
- A requester sees a plain-language status. For a successful review, use **Review and share summary** to edit the private draft. Verify that the message contains no sensitive information. **Share summary** publishes only the text you approve to that requester’s ticket. Approval alone never publishes the draft. A new review archives the old summary.
- Corrections happen only when the reviewer requests one for an eligible rejection. Each revision uses a fresh scan and independent review with the same operation and targets. Every attempt counts toward the daily limit. With default settings one submission can use up to four CLI runs. Setting the revision limit to 2 can use up to six. Conflicts, invalid replies, usage errors and authentication failures stop automatic processing.
- **Owner diagnostics** show the stage, attempt number, elapsed model times, coverage and stopping reason when available. **Previous revisions** preserves earlier assessments. For a ticket reviewed before this release, use **Check existing rules** to inspect permission suggestions locally. **Revise with Codex** starts a fresh review under the current policy and may use credits. Updates never resubmit tickets.

## What can be proposed

- Motion or occupancy lighting, lights off after a vacancy delay, daily lights on, and door or window reminders after 1–59 minutes. Reminders require a mapped phone. Time windows use local time at trigger completion. Motion lights have no built-in off timer.
- Up to eight literal changes on one explicitly allowed rule. Eligible fields include clock times, brightness percentages and transitions on allowed light targets. The saved definition must match the loaded configuration. Dynamic or incompatible rules may have no editable fields.
- Native dashboard tile additions appear as design previews for compatible views. Broader requests can receive a written implementation plan, limitations and tests. Dashboard changes and advisory plans always stay at the design stage.

## How to interpret a scan

When an owner is configured and deployment is off, the app performs a local scan on startup. The app log shows the sign-in status and aggregate counts. No home data is sent to Codex by this check. If Home Assistant is still starting, retry **Scan home** in Owner settings.

A controller has a detected write or a potential call path to one. Rules listening for the same event can appear in the surrounding context. Only an event producer can trigger another listener through that event. Event payload filters and conditions still need human review.

Feature Desk checks loaded automations and scripts, scenes, helper definitions, entity and device relationships, labels, floors, areas, light groups, dashboard layouts, controls, resources and dashboard guidance. It follows references and ranks relevant material for each request. The owner can see missing and abridged sources. A missing required source or a detected conflict blocks approval. Changed settings or definitions require a new review.

A scan is a snapshot. It cannot prove the behavior of arbitrary templates, blueprints, disabled or external rules, custom JavaScript cards or physical devices. Inspect warnings and test the actual behavior before trusting any future installation. Review the selected plan and its dependencies even when the automated reviewer accepts it.

## Privacy and account usage

Use separate household accounts through a current Home Assistant Supervisor. Requesters can see their own tickets and owner messages. The private rule scan, reviewer notes and proposals stay in the owner view. The app has privileged Home Assistant Core access. Only install trusted source. The Codex process runs separately with a restricted environment, no Supervisor token and no API key fallback.

Local scans stay on the server. A Codex job sends the request, recent discussion, allowed devices, selected configuration and UI excerpts, entity names, guide text and household guidance to OpenAI. Filtering can miss sensitive content. Review these sources before enabling automation. Automatic processing permits the listed users to consume your Codex allowance and send this context without another prompt.

[Codex usage](https://chatgpt.com/codex/settings/usage) depends on your signed-in account. The app cannot verify your plan or balance. Existing credits may be consumed after included usage. A reported limit pauses the job. The job cap controls submissions. Token use and charges can vary. Jobs run one at a time with a four-minute timeout per CLI step.

## Recovery and change history

- **Paused** requires owner retry. **Manual**, **Conflict**, **Design** and **Review failed** need owner review. Use **Ask a question** to get clarification. Prior revisions and activity remain available.
- If live deployment is enabled separately in the future, each install needs explicit owner approval and a fresh check. Failed verification triggers a guarded rollback only when the current definition exactly matches the proposed result. A new automation is removed, or an edit is reversed and read back. **Roll back** uses the same safeguards for verified installations.
- **Inspect** means the outcome is uncertain. Check the saved configuration, running state and traces in Home Assistant. **Recheck installation** verifies without creating a duplicate. Rollback cannot undo physical actions that already happened. Removing the app does not undo installed rules.
- SQLite tickets and history live in `/data/tickets.db`. Protect the host, backups and VM snapshots. The local Codex credential folder `/data/codex` is excluded from app backups. Sign in again after restoration when needed.
