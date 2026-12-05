# Uptime

Self-hosted AWS uptime monitoring in your own account.

## Why

- You own the data, DNS, costs, and infrastructure.
- You get a public status page plus a private admin UI.
- You can run checks from multiple AWS regions without relying on a third-party monitoring vendor.

## How

The system uses one home-region management Lambda for:

- public status page
- admin UI and API
- central orchestration

It invokes worker Lambdas in any regions you enable. Check history is stored in
DynamoDB, and the admin key is stored in Secrets Manager for the CloudFormation
bootstrap path.

## Features

- HTTP and TCP checks
- Multi-region probes
- Per-host worker-region targeting
- Public status page
- Admin UI
- Password-only admin auth, with optional admin IP allowlisting
- Optional Cloudflare Access admin login (per-user identity and MFA via your identity provider)
- Status-page themes, brand name, logo, and title
- Status-page maintenance notice and public subscribe links
- Custom-domain deploy/destroy flow from the admin UI using CloudFront + ACM, with manual DNS record instructions
- Per-host alerts via SNS, Slack (incoming webhook) and a generic signed webhook
- Admin notification settings for defaults, quiet hours, reminder cadence, sleep windows, and maintenance muting
- Notification controls roadmap: recipient/channel routing, recurring reminders, snooze/delay, quiet hours, sleep windows, TTL where supported
- Metrics roadmap: per-region uptime, host counts, runtime, RAM, execution counts, failures, and latency summaries
- DynamoDB TTL-based retention
- Configurable retention, with `90` days as the default

## Deployment Options

- CloudFormation: the supported install path
- Terraform: unmaintained and drifted from CloudFormation (for example it
  stores the admin key in SSM instead of Secrets Manager); not recommended.
  Terraform setup lives in [terraform/README.md](/Users/assi/Work/repos/maimon33/uptime/terraform/README.md)
- SAR: good future packaging layer on top of the CloudFormation flow

## Deploying from GitHub

The **Deploy** workflow (Actions → Deploy → Run workflow, `main` only) runs the
tests, deploys the management code and probes (`scripts/deploy-new-version.sh`),
then compares the live stack with `cloudformation/uptime-bootstrap.yaml`
(`scripts/stack-diff.sh`). It also runs the comparison on every merge that
changes the template.

- Only people with write access can start it. Jobs run in the `production`
  environment, which only allows `main`, and the AWS role
  (`cloudformation/github-deploy-role.yaml`, deployed once by hand) trusts only
  that environment.
- GitHub never applies stack changes. When the stack differs, the run summary
  and an admin console banner list the pending changes; a human runs
  `./scripts/deploy-cf-template.sh <region>`, which clears the banner.
- Read-only mode stays manual (`scripts/set-management-readonly.sh`): it edits
  the management role's IAM policy, which the GitHub role is not allowed to do.

## CloudFormation

The official public bootstrap template is hosted in the `www.maimons.dev`
bucket (`eu-west-1`). Use the path-style URL below; the virtual-hosted
`www.maimons.dev.s3.amazonaws.com` form fails TLS because the bucket name
contains dots. The object must be publicly readable for these links to work.
Official home regions currently supported by the artifact mapping:

- `us-east-1`
- `eu-west-1`
- `eu-central-1`
- `ap-southeast-1`

One-click console link:

```text
https://console.aws.amazon.com/cloudformation/home?region=us-east-1#/stacks/quickcreate?templateURL=https://s3.eu-west-1.amazonaws.com/www.maimons.dev/uptime/cloudformation/uptime-bootstrap.yaml
```

CLI:

```bash
aws cloudformation deploy \
  --region us-east-1 \
  --stack-name uptime \
  --template-url https://s3.eu-west-1.amazonaws.com/www.maimons.dev/uptime/cloudformation/uptime-bootstrap.yaml \
  --capabilities CAPABILITY_NAMED_IAM
```

Template updates:

```bash
./scripts/deploy-cf-template.sh eu-central-1
```

The stack region becomes the **home region**. That region hosts:

- management Lambda
- status page and admin page
- EventBridge schedule
- DynamoDB tables
- Secrets Manager admin key

## Authentication

Two admin-auth modes:

- `Admin token` (default)
  The admin key lives in Secrets Manager and `/admin` uses it as a bearer
  token for the API. Strongly consider setting `AdminAllowedIpCidrs` to limit
  `/admin` and `/api/*` to trusted networks.
- `Cloudflare Access`
  Set `CloudflareOriginSecret` and front the Function URL with the Worker in
  `cloudflare/worker.js`; admin is then only reachable through Cloudflare and
  Access is the login.

Full guide: [Authentication Guide](docs/authentication.md)

`AdminApiKey` is optional. If you leave it blank, the stack generates one in
Secrets Manager:

```bash
aws secretsmanager get-secret-value \
  --secret-id uptime/admin-key \
  --query SecretString \
  --output text
```

If the secret was auto-generated, the admin token is in the `password` field.

Open `/admin` and enter the token there. The browser stores it for the current
session and sends it as a bearer token to the admin API.

## Alerts

Each host picks its channels in the host editor: SNS (per-host topic ARN),
Slack and Webhook. Slack and webhook destinations are set once in the admin
Notifications tab. Alerts fire on confirmed DOWN and on RECOVERED.

Webhook requests are a JSON POST:

```json
{"event": "DOWN", "host_id": "...", "name": "api", "url": "https://api.example.com",
 "time": "2026-12-05T10:00:00+00:00", "subject": "[DOWN] api", "message": "...",
 "regions": [{"region": "il-central-1", "status": "down", "latency_ms": 0, "status_code": 503, "error": "..."}]}
```

Use **Send test** in each channel's section to check the URL before saving (test payloads have `"event": "TEST"`).

If a signing secret is set, verify `X-Uptime-Signature: sha256=<hex>` as
HMAC-SHA256 of the raw request body with that secret.

## Cost

Typical cost is low. For example, `10` hosts, `3` worker regions, `1` minute
checks, and `90` day retention is usually still in the low single-digit USD per
month range, depending on traffic and AWS free tier coverage.

The app also includes a built-in cost estimator at `/api/cost`.

## More

- Deploy latest version:
  `./scripts/deploy-new-version.sh eu-central-1`
  Optional second argument: an SNS topic ARN for deployment notifications.
- Terraform usage: [terraform/README.md](/Users/assi/Work/repos/maimon33/uptime/terraform/README.md)
- CloudFormation templates: [cloudformation](/Users/assi/Work/repos/maimon33/uptime/cloudformation)
- Packaging scripts: [scripts](/Users/assi/Work/repos/maimon33/uptime/scripts)
