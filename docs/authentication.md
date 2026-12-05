# Authentication Guide

Two admin-auth modes:

- **Admin token** (default): a shared token from Secrets Manager, sent as a
  bearer token to `/api/*`.
- **Cloudflare Access**: when `CloudflareOriginSecret` is set, admin is only
  reachable through your Cloudflare zone and Access is the login (per-user
  identity, MFA from your identity provider).

## Option 1: Password Only

The default flow, and the fallback when Cloudflare mode is off.

How it works:

- CloudFormation stores an admin key in Secrets Manager.
- `/admin` asks for that key once.
- The browser stores it in session storage and sends it as a bearer token to
  `/api/*`.

Recommended hardening:

- Set `AdminAllowedIpCidrs` in CloudFormation.
- Keep the admin URL private.
- Rotate the admin key periodically.
- Prefer a long random key instead of a human password.

Example allowlist values:

```text
203.0.113.10/32
203.0.113.0/24,198.51.100.0/24
2001:db8::/48
```

Behavior of `AdminAllowedIpCidrs`:

- It protects `/admin` and `/api/*`.
- It does not affect the public status page.
- It checks the connecting IP only (forwarding headers are ignored), so put it
  on the raw Function URL, not behind a proxy. In Cloudflare mode it checks
  `CF-Connecting-IP` instead.

When to use this:

- very small trusted team
- low login frequency
- you want the least setup today

## Option 2: Cloudflare Access

Put the Lambda Function URL behind a proxied Cloudflare hostname, fronted by a small Worker (`cloudflare/worker.js`), and let Cloudflare Access be the admin login. A Worker is used because Lambda Function URLs reject requests whose Host is a custom domain, and Cloudflare's Host header rewrite is Enterprise-only.

How the Lambda enforces it when `CloudflareOriginSecret` is set:

- `/admin` and `/api/*` return 403 unless the connecting IP is a Cloudflare IP (list fetched from `https://api.cloudflare.com/client/v4/ips` on cold start, with a built-in fallback) **and** the `X-Origin-Secret` header matches the secret.
- Requests that pass are treated as signed in; the admin UI skips the token prompt. The admin token no longer works on the raw Function URL.
- `AdminAllowedIpCidrs`, if set, is checked against `CF-Connecting-IP`. Through the Worker this is not a reliable visitor IP, so leave the allowlist empty; Access is the protection.
- `/` and `/history` stay public.

The secret header proves the request went through *your* zone. A Cloudflare IP alone does not: any Cloudflare customer can proxy to your Function URL.

### Setup

Do the Cloudflare steps first. Until the secret is set on the stack, nothing changes.

1. In a terminal you keep open: `SECRET=$(openssl rand -hex 32); echo -n "$SECRET" | pbcopy`.
2. Workers & Pages > Create > **Start with Hello World** (not a static-assets template, which cannot take variables). Name it `uptime-proxy`, deploy, then replace its code with `cloudflare/worker.js` and deploy again.
3. Worker > Settings > Variables and Secrets: `ORIGIN_HOST` (Text) = the Function URL host (`<id>.lambda-url.<region>.on.aws`); `ORIGIN_SECRET` (Secret) = the secret.
4. Worker > Settings > Domains & Routes: **disable `workers.dev` and Preview URLs**. Otherwise `uptime-proxy.<account>.workers.dev` adds the secret outside Access and becomes an open admin door. Then add a **Route** `uptime.maimons.dev/*`.
5. DNS: make the hostname's record **proxied** (the target is unused because the Worker handles every request; pointing it at the Function URL host keeps it readable).
6. Zero Trust > Access > Applications > Add > **Self-hosted**: hostnames `uptime.maimons.dev` with paths `admin` and `api`, an **Allow** policy for your email(s), login method one-time PIN (or Google, GitHub...). Leave any Browser Isolation option off; it only works for private destinations.
7. Check `/admin` and `/api/hosts` on the domain return a 302 to `<team>.cloudflareaccess.com` and `/` returns 200. **Do not continue until they do**: with the mode on and no Access in front, anyone reaching the Worker is signed in.
8. In the same terminal, apply the secret and clear the IP allowlist:

```bash
CF_CLOUDFLARE_ORIGIN_SECRET="$SECRET" CF_ADMIN_ALLOWED_IP_CIDRS= ./scripts/deploy-cf-template.sh eu-central-1
```

9. Check the admin UI loads on the domain without a token prompt, and `/admin` on the raw Function URL returns 403.

### Recovery

If Cloudflare is down or misconfigured, turn the mode off (admin returns to the admin token on the Function URL):

```bash
CF_CLOUDFLARE_ORIGIN_SECRET= ./scripts/deploy-cf-template.sh eu-central-1
```

Rotate the secret by changing the Worker's `ORIGIN_SECRET` and redeploying the stack with the new one; admin is blocked between the two steps.

### Scripts

Scripts calling `/api/*` through Cloudflare need an Access service token (`CF-Access-Client-Id` / `CF-Access-Client-Secret` headers) allowed by a Service Auth policy.

## Choosing Between Them

Choose the admin token if:

- you need the app working immediately with no extra setup
- you only have a few trusted operators
- you can restrict access with `AdminAllowedIpCidrs`

Choose Cloudflare Access if:

- you want real user identities and MFA
- your domain is already on Cloudflare
- you want admin closed on the raw Function URL

## CloudFormation Parameters

Relevant parameters in `cloudformation/uptime-bootstrap.yaml`:

- `AdminApiKey` (blank = auto-generate in Secrets Manager)
- `AdminAllowedIpCidrs`
- `CloudflareOriginSecret` (see Option 2)

Admin token with an IP allowlist:

```bash
CF_ADMIN_ALLOWED_IP_CIDRS=203.0.113.10/32 ./scripts/deploy-cf-template.sh eu-central-1
```

## Cost Notes

- The admin token has no extra cost beyond Secrets Manager.
- Cloudflare Access is free for up to 50 users; the Worker fits the Workers
  free tier (100k requests/day) for a status page of this size.
