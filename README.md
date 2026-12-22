# HA Feature Desk

A Home Assistant app for reviewing household feature requests with Codex CLI. Household members submit requests in Home Assistant. The owner can inspect related rules, request clarification and review a proposed change on a phone or desktop.

**Preview mode is the default.** Approval records a decision. Installing an automation requires a separate owner action with deployment explicitly enabled. Dashboard proposals stay in preview.

## Install on Home Assistant OS

Requires an amd64 machine and a current Supervisor with authenticated Ingress.

1. In **Settings → Apps → Install app**, open the menu and choose **Repositories**.
2. Add `https://github.com/kkartas/ha-feature-desk` and refresh the store.
3. Install **HA Feature Desk** from this repository. Supervisor builds the app from source on your host.
4. Start the app and open **My account**. Copy your Home Assistant user ID to the app's `owner_id` option. Keep `enable_deployment` false. Save and restart only Feature Desk.
5. Read the [operator guide](feature_desk/DOCS.md) before connecting Codex or enabling automatic processing.

The local app and the repository app have separate data directories. A first installation from GitHub starts with an empty inbox. Keep your local installation for access to previous tickets. Never commit your options, tickets, credentials, backups or household configuration.

## What it does

- A local scan identifies related automations, scripts, scenes, helpers, groups and dashboard controls. Local checks do not start a Codex job.
- Authorized jobs send selected context to Codex for a structured proposal and a separate review. The app uses ChatGPT sign-in and supplies no API key. Check your usage and credits before enabling automatic processing.
- The owner sees private technical findings, permission suggestions, revision history and diagnostics. A design can be approved separately from installation. The app checks for configuration changes before recording approval.
- Requesters see a plain-language status and any summary the owner explicitly shares. Technical reports stay private.
- A correctable rejection can trigger one automatic revision by default. Each attempt counts against the daily limit. Set `revision_limit` to 0 to disable corrections or 2 for up to two corrections.
- Optional Companion App messages link the owner to authenticated review and keep the requester informed.

Home Assistant grants the app privileged Core API access. Review the source and release changes before installation. Read the [security and data handling notes](feature_desk/DOCS.md#privacy-and-account-usage).

## Updating

Supervisor tracks the `version` in [config.yaml](feature_desk/config.yaml) on the default branch. Keep the same repository URL, app folder and slug. Back up the installed app and review the [changelog](feature_desk/CHANGELOG.md) before updating. Sign in again after restoration if necessary.

## Development

Use Python 3.12 with websockets 15.0.1. Browser tests also need Playwright and Chromium at /usr/bin/chromium. Tests use synthetic data and local fixtures. The isolated container check expects a signed-out CLI.

```sh
PYTHONPATH=feature_desk python -m unittest discover -s tests
PYTHONPATH=feature_desk python tests/browser.py
PYTHONPATH=feature_desk python tests/browser_v2.py
docker build -t feature-desk:test feature_desk
docker run --rm --network none -i feature-desk:test python - < tests/container_check.py
```

For each release, run these checks, review staged files for private information, bump the app version and update the changelog together. Publish only verified commits to the default branch.
