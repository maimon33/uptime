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
- `terraform/` — unmaintained, drifted from CFN (SSM admin key vs Secrets Manager). Do not treat as a source of truth.
- `scripts/deploy-new-version.sh` — publishes artifacts and updates the live management Lambda + all workers.
- `scripts/deploy-cf-template.sh` — applies template changes to an existing stack.
- `scripts/render_ui_preview.py` — renders static UI previews into `dist/preview/`.
- `DESIGN.md` — design system for the inline UI.
- `tests/` — pytest; loads both `handler.py` modules via importlib with distinct names and mocks boto3.

## Conventions / decisions

- Worker writes raw check rows; orchestrator (`_apply_aggregate_updates`) writes host aggregate status, and `_write_history_day_summary` writes per-day summary rows. Alerts are sent only by the orchestrator.
- `uptime-hosts` table also holds `__settings__` and `__region__<name>` records; check history summaries live under `__history_summary__` in the checks table.
- Host status = majority of reporting regions: down only if more than half are down; a minority down is `degraded`.
- Soft-fail: status flips to down and alerts only after `alert_after_consecutive_failures` (default 2) consecutive down runs. First confirmed down alerts even from `unknown`.
- Admin auth: bearer token only (`Authorization` header); no `?key=` query auth. Query strings are not logged.
- Admin IP allowlist (`ADMIN_ALLOWED_IP_CIDRS`) checks only `requestContext.http.sourceIp`. Forwarding headers are ignored, so through the optional app-created CloudFront custom domain the allowlist sees edge IPs (use WAF there).
- API 500s return only `{error, request_id}`; tracebacks go to CloudWatch logs.
- Public `/` page is cached in-process for 30s (`STATUS_PAGE_CACHE_SECONDS`).
- Management Lambda has reserved concurrency (`ManagementReservedConcurrency`, default 5; 0 = unreserved).
- Runtime-created IAM (worker role) stays in `regions.py`, not in the template. Worker role: logs + DynamoDB `PutItem`/`Scan` only.
- Public template URL must be path-style (`https://s3.eu-west-1.amazonaws.com/www.maimons.dev/...`); the dotted bucket breaks virtual-hosted TLS.

## Known issues

- Deploy gap: CI (`.github/workflows/publish.yml`) only tests and publishes artifacts/templates; the live stack is updated only when someone runs `scripts/deploy-new-version.sh` (code) or `scripts/deploy-cf-template.sh` (template) manually.
- Cognito is half-built: CFN can provision the pool/client/domain and `/admin` has direct username/password + MFA challenge login, but there is no managed-login redirect flow or token refresh, and CFN parameter descriptions still call it a "later integration".
- Existing `uptime-monitor` roles keep the old broader policy; `regions.py` only writes the policy when it creates the role.
- Notification settings (quiet hours, reminders, sleep, TTL) are stored but mostly not enforced; alerts are transition-only to the per-host SNS topic.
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
