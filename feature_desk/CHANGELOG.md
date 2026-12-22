# Changelog

## 0.2.4

- Review private technical assessments separately from requester-facing drafts. Owners can edit and share a summary after review.
- Record design approval without authorizing installation. Show permission suggestions without changing any access.
- Distinguish blocking issues, warnings and recommendations. Show owners timing, validation stage, retry outcomes and previous revisions.
- Allow one automatic correction by default after a correctable rejection. Set `revision_limit` to 0, 1 or 2. Every attempt counts toward the rolling daily limit. Existing tickets stay unchanged until resubmitted.

## 0.2.3

- Accept design summaries up to 12,000 characters and review explanations up to 8,000 characters. Keep the existing restrictions on actionable fields and edits.
- Identify invalid fields in the owner's activity log without echoing private values. Paused jobs still require an owner retry.

## 0.2.2

- Distinguish shared triggers and passive observers from actual lighting controllers. Follow script calls, scene activations, automation triggers and explicit event producers.
- Check scan coverage once at startup for configured preview installations. Only aggregate counts and sign-in status appear in the local app log. No Codex job is started.

## 0.2.1

First repository release for Home Assistant OS on amd64.

- Scan current rules, scripts, scenes, device relationships and dashboards before review.
- Review restricted edits, new automation proposals, dashboard tile designs and written plans.
- Track approval history and block approval when the reviewed configuration changes.
- Use the installed app's own Ingress link for mobile review.
- Start with empty household settings, automatic processing off and deployment disabled.

A repository installation has its own inbox and sign-in. Existing local installations remain separate.
