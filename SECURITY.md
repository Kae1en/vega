# Security policy

## Supported versions

Security fixes are provided for the latest released version only (currently the 1.14.x line). There is no
long-term support branch.

## Reporting a vulnerability

Please do **not** open a public issue for a security problem.

Use GitHub's private vulnerability reporting on this repository (**Security → Report a vulnerability**). If
private reporting is not available, contact a maintainer directly through the repository's listed contact
channel.

Include:

- the affected version (`/healthz` returns it) and deployment details (reverse proxy, Termux/Linux, etc.);
- steps to reproduce or a proof of concept;
- the impact you believe it has;
- any relevant logs or requests, with API keys, passwords, `.env` values and `data/` contents removed.

You can expect an initial acknowledgement on a best-effort basis, normally within a few days. There is no bug
bounty and no guaranteed SLA. Please allow time for a fix and release before public disclosure.

## Security model and deployment checklist

Vega is designed to be run by a trusted operator. Keep the following in mind when exposing it beyond
`127.0.0.1`:

- **Admins are fully trusted.** An admin can configure upstream channel URLs and custom model endpoints, make
  the server call those URLs (**Test** / **Fetch models**), create API keys, edit users and view request
  metadata. Only give admin access to people you would trust with network access from the host.
- **Protect `data/`.** Upstream provider API keys are stored in clear text in `data/gateway.db` because they
  must be sent upstream. The data directory is created `chmod 700`; the SQLite file, `secret.key` and the
  first-run password file are `chmod 600`. Treat backups of `data/` as secrets. Client keys (`sk-gw-…`) are
  stored as SHA-256 hashes only.
- **Use HTTPS in front of it.** Put the app behind a TLS-terminating reverse proxy you control, set
  `GATEWAY_COOKIE_SECURE=1`, and set `GATEWAY_PUBLIC_URL` to the public origin. HSTS is sent automatically
  when `GATEWAY_COOKIE_SECURE=1` or the request arrives over HTTPS. Only set `GATEWAY_TRUST_PROXY=1` when a
  trusted proxy overwrites/appends `X-Forwarded-For`.
- **Run one worker process.** Login throttles, email-send throttles and API-key RPM limits are in-memory and
  per process. SQLite is intended for a single process.
- **Sessions.** Admin and portal sessions are signed `HttpOnly`, `SameSite=Lax` cookies. Changing the admin
  password invalidates all other admin sessions; changing or resetting a customer password, or suspending the
  account, invalidates that customer's existing portal sessions. Rotating `GATEWAY_SECRET_KEY` (or deleting
  `data/secret.key` if generated) signs everyone out.
- **CSRF and XSS.** State-changing requests outside `/v1/*` are rejected when a browser supplies a mismatched
  `Origin` or `Referer`. Pages use a per-request CSP nonce and load all CSS/JS locally (no CDN). User and
  admin-supplied values are HTML-escaped; dynamic JavaScript writes use text nodes or escaped markup.
- **Body limits.** `GATEWAY_MAX_BODY_MB` caps request bodies on all routes, including streamed/chunked
  requests. Relay routes log their own `413`; other routes are capped before parsing.
- **OAuth avatars.** When linking or signing up through GitHub/Google, avatar downloads are restricted to an
  allow-list of provider/avatar hosts over HTTPS, with credentials, private addresses and unchecked redirects
  rejected.
- **Request logs** store metadata only (who, model, channel, tokens, cost, latency, IP). Prompts and
  completions are not stored. Failed requests keep at most the first 1000 characters of the upstream error.

If you find a way around any of these controls, please report it privately as described above.
