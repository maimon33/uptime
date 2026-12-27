# AI_STATE — Uptime

Shared context for AI tools working on this repo. Keep it current.

## Purpose & stack

- Self-hosted multi-region uptime monitoring in the user's own AWS account: public status page, admin UI/API, SNS alerts.
- Python 3.12 Lambdas, DynamoDB, Secrets Manager, EventBridge, Lambda Function URL; deployed with CloudFormation.

## Key files

- `src/management/handler.py` — management Lambda (~8k lines, inline HTML/CSS/JS): public status/history pages, admin SPA, `/api/*`, and the every-minute orchestrator. Do not split it.
- `src/management/regions.py` — deploys/tears down regional worker Lambdas and creates the shared `uptime-monitor` IAM role at runtime via boto3.
- `src/monitor/handler.py` — regional worker: scans enabled hosts, runs HTTP/TCP checks, writes check rows to the home-region checks table, returns per-host results to the orchestrator.
- `src/management/_monitor_handler.py` — generated copy of the worker bundled by `scripts/package.sh` (gitignored). Never edit directly.
- `cloudformation/uptime-bootstrap.yaml` — supported home-region stack. `uptime-artifacts.yaml` — artifact bucket.
- `cloudflare/worker.js` — Cloudflare Worker that proxies the custom domain to the Function URL and adds `X-Origin-Secret` (Host rewrite is Enterprise-only, so a Worker is required). Deployed by hand in the Cloudflare dashboard.
- `terraform/` — unmaintained, drifted from CFN (SSM admin key vs Secrets Manager). Do not treat as a source of truth.
- `scripts/deploy-new-version.sh` — publishes artifacts and updates the live management Lambda + all workers.
- `scripts/deploy-cf-template.sh` — applies template changes to an existing stack; refreshes the stack banner via `stack-diff.sh` at the end.
- `scripts/stack-diff.sh` — never-executed change set vs the live stack; records the result with the direct-invoke action `record_stack_diff` (settings keys `stack_pending_changes`, `stack_checked_at`, `stack_checked_sha`) for the admin banner.
- `.github/workflows/deploy.yml` — manual code deploy + stack diff (also on template merges). Shares concurrency group `uptime-artifacts` with `publish.yml`.
- `cloudformation/github-deploy-role.yaml` — stack `uptime-github-deploy` (eu-central-1), role `uptime-github-deploy`; trust = `repo:maimon33/uptime:environment:production`. No IAM, stack updates explicitly denied. Deployed by hand; ARN is the `production` environment secret `AWS_DEPLOY_ROLE_ARN`.
- `scripts/render_ui_preview.py` — renders static UI previews into `dist/preview/`.
- `DESIGN.md` — design system for the inline UI.
- `tests/` — pytest; loads both `handler.py` modules via importlib with distinct names and mocks boto3.

## Conventions / decisions

- Worker writes raw check rows; orchestrator (`_apply_aggregate_updates`) writes host aggregate status, and `_write_history_day_summary` writes per-day summary rows. Alerts are sent only by the orchestrator.
- `uptime-hosts` table also holds `__settings__`, `__region__<name>` and `__audit__<time>#<id>` records (audit rows can carry `enabled`/`url`); the worker skips every `host_id` starting with `__`; check history summaries live under `__history_summary__` in the checks table.
- Host status = majority of reporting regions: down only if more than half are down; a minority down is `degraded`.
- Soft-fail: status flips to down and alerts only after `alert_after_consecutive_failures` (default 2) consecutive down runs. First confirmed down alerts even from `unknown`.
- Admin auth: bearer token only (`Authorization` header); no `?key=` query auth. Query strings are not logged.
- Admin IP allowlist (`ADMIN_ALLOWED_IP_CIDRS`) checks only `requestContext.http.sourceIp`. Forwarding headers are ignored, so through the optional app-created CloudFront custom domain the allowlist sees edge IPs (use WAF there).
- Alert channels: per host `alert_enabled`+`alert_sns_arn` (SNS), `alert_slack`, `alert_webhook`; Slack/webhook URLs and the webhook signing secret are global settings (`notifications_slack_*`, `notifications_webhook_*`) and a channel only sends when also enabled globally. `_send_alert` fans out per channel; one failure does not block others; each send is audited as `alert_sent` with `channel`. Channel URLs/secret are redacted in settings write logs (`SECRET_SETTINGS`).
- Cloudflare mode (`CLOUDFLARE_ORIGIN_SECRET` / `CloudflareOriginSecret`, empty = off): `/admin` and `/api/*` require a Cloudflare source IP **and** a matching `X-Origin-Secret` header; passing requests are authenticated (Cloudflare Access is the login), and direct Function URL admin access, bearer token included, is blocked. Only then is `CF-Connecting-IP` trusted, and the IP allowlist applies to it; through the Worker that IP is unreliable, so the allowlist is left empty. Setup and recovery: `docs/authentication.md` Option 3.
- `deploy-cf-template.sh` reuses previous values only for parameters the stack already has; an empty `CF_ADMIN_ALLOWED_IP_CIDRS=` or `CF_CLOUDFLARE_ORIGIN_SECRET=` clears that parameter.
- API 500s return only `{error, request_id}`; tracebacks go to CloudWatch logs.
- Public `/` page is cached in-process for 30s (`STATUS_PAGE_CACHE_SECONDS`).
- Management Lambda has reserved concurrency (`ManagementReservedConcurrency`, default 5; 0 = unreserved).
- Runtime-created IAM (worker role) stays in `regions.py`, not in the template. Worker role: logs + DynamoDB `PutItem`/`Scan` only.
- Management role DynamoDB actions must cover every boto3 table call in `src/management/` (`batch_writer` = `BatchWriteItem`); `tests/test_iam.py` enforces this.
- Host-row `update_item` calls use `attribute_exists(host_id)` so a concurrent orchestrator run or edit cannot recreate a deleted host.
- Host delete removes the host row first, then its check rows (leftovers expire via TTL if the Lambda times out).
- Worker checks TLS certificate expiry at most once per 24h per region; the cached value rides on `region_statuses[region].ssl_checked_at`.
- Worker does not follow redirects when the expected status is 3xx. TCP hosts must include a port (validated on create/update).
- Public template URL must be path-style (`https://s3.eu-west-1.amazonaws.com/www.maimons.dev/...`); the dotted bucket breaks virtual-hosted TLS.

## Known issues

- Code deploys run from the GitHub Deploy workflow (manual trigger) or `scripts/deploy-new-version.sh`. Stack (template) changes are human-only via `scripts/deploy-cf-template.sh`; GitHub only detects them.
- `publish.yml` only runs on pushes touching `src/`, `cloudformation/` or build scripts; test-only changes don't trigger CI.
- Existing `uptime-monitor` roles keep the old broader policy; `regions.py` only writes the policy when it creates the role.
- Notification settings (quiet hours, reminders, sleep, TTL) are stored but mostly not enforced; alerts are transition-only (DOWN / RECOVERED).
- Metrics roadmap (runtime/RAM/execution per region) is not implemented beyond check history and latency.
- Custom-domain rollout (ACM + CloudFront) never edits DNS; the app prints the records to create.
- Anonymous GET of the public bootstrap template currently returns 403, so the README one-click link fails until the object is made public.
- `publish.yml` summary still prints virtual-hosted template URLs.

## Session Log

### 2026-12-03 — Hardening and correctness pass (branch `hardening`)
- Removed `?key=` admin auth and query-string logging; admin SPA no longer bootstraps from `?key=`.
- API 500s no longer return tracebacks.
- IP allowlist uses Function URL source IP only; removed CloudFront-header skip.
- Worker: expected non-2xx codes can be up; paginated host scan.
- Orchestrator: majority-of-regions status, alert on unknown→down, latency average excludes down checks.
- 30s cache for public status page; `ManagementReservedConcurrency` CFN parameter.
- Trimmed worker IAM policy; Terraform marked unmaintained; README template URL fixed.
- Added pytest suite and a `test` job that gates publishing.
- Replaced `STATE.md` with this file.
- Follow-up: make bootstrap template object public; update existing worker role policy; consider CloudFront-aware allowlisting via WAF.

### 2026-12-04 — Fix host delete and review follow-ups (branch `fixes-and-improvements`)
- Host delete returned 500: the management role lacked `dynamodb:BatchWriteItem` (used by `batch_writer`); "Purge old checks" also failed. Added the action plus an IAM coverage test.
- Conditional host updates, delete ordering/logging, daily SSL check, 3xx no-redirect, TCP port validation, Cognito cache eviction.
- Follow-up: apply the template to the live stack (`scripts/deploy-cf-template.sh`) and deploy code (`scripts/deploy-new-version.sh`).

### 2026-12-04 — Cloudflare Access mode for admin
- Deploying the hardening changes blocked `/admin` via the CloudFront custom domain (allowlist saw edge IPs). Decided to move admin behind Cloudflare Access instead.
- Added `CloudflareOriginSecret` parameter and the Cloudflare origin gate (IP range + secret header); admin UI skips the token prompt in this mode.
- Decisions: Access is the only admin login in this mode; direct Function URL admin is blocked; secret is a NoEcho parameter in a Lambda env var (readable by anyone who can view the function config).
- Live since 2026-12-04: `uptime.maimons.dev` → Cloudflare (proxied) → Worker `uptime-proxy` → Function URL; Access app on `/admin` and `/api` (team `muddy-violet-0950`); secret set; IP allowlist cleared. The old CloudFront distribution is unused.
- Follow-up: ~~remove the unused CloudFront distribution~~ (done 2026-12-05), ~~remove Cognito~~ (done 2026-12-05), and the CloudFront/ACM custom-domain code; move scripts to Access service tokens; optionally verify the Access JWT in the Lambda.

### 2026-12-05 — Remove Cognito; clean up unused AWS resources
- Merged PRs #2 and #4 (#3 closed when its base branch was deleted; #4 replaced it). Live code and template match `main`.
- Deleted the unused CloudFront distribution and ACM certificate for `uptime.maimons.dev`; reset custom-domain settings. The ACM validation CNAME in Cloudflare DNS must be removed by hand.
- Removed Cognito end to end: template parameters/resources/IAM/outputs, server auth and `/api/account` + `/api/cognito/*`, the Account tab, login challenge UI, cost-estimator Cognito line, helper scripts. Admin auth is now admin token or Cloudflare Access only.
- `terraform/` still mentions Cognito; it is unmaintained and was left alone.

### 2026-12-05 — Slack and webhook alert channels
- Added Slack (incoming webhook) and generic webhook (JSON POST, optional HMAC-SHA256 `X-Uptime-Signature`) alongside SNS.
- Decisions: destinations are global (Notifications tab), hosts only toggle channels; channel fields stay hidden until the channel's toggle is on; URLs must be https.
- Audit event renamed from `sns_alert_publish` to `alert_sent` (older audit rows keep the old name).
- Follow-up: ~~no "send test alert" button yet~~ (added: `POST /api/notifications/test` with the form's unsaved URL/secret; audited as `alert_test_sent`).

### 2026-12-05 — Fix admin tab switching (PANES regression)
- PR #5's Cognito removal deleted JS functions by cutting from one function to the next, which also removed the top-level `const PANES` between them; every tab switch threw `ReferenceError`.
- Restored `PANES` (without `account`). Added `tests/test_admin_js.py`, which runs the rendered admin JS in node with a stub DOM and opens every tab, failing on any ReferenceError. `node --check` alone only catches syntax errors.
- Deploy only after the `main` CI run finishes: `deploy-new-version.sh` and CI publish to the same `staging/<sha>/` path and collide if run together.

### 2026-12-05 — GitHub deploy workflow + stack diff banner
- Added `deploy.yml` (manual code deploy, main only, `production` environment) and the `uptime-github-deploy` role, defined in the repo and deployed by hand.
- Decision (user): full stack deploys stay with humans. GitHub creates a change set, never executes it, and reports pending changes in the run summary and an admin banner.
- Read-only toggling is not in GitHub: it needs `iam:PutRolePolicy` on the management role, which would let the workflow grant itself anything through that role.
- `publish.yml` and `deploy.yml` share a concurrency group, so deploys no longer race CI on `staging/<sha>/`.

### 2026-12-27 — Worker no longer probes audit records
- The worker scan excluded only settings and region records, so audit rows with `enabled=true` were checked every minute (a removed host kept being probed). It now skips all `__` records; regression test added.
- Enabled TTL (`ttl`) on `uptime-hosts` in the template so expired audit rows are removed. Only audit and legacy `__history_day__` rows carry `ttl`; never write it on host, settings or region records.
