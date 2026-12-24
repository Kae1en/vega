# Vega

![Vega — Every model. One API.](docs/assets/banner.webp)

Vega is a self-hosted, multi-protocol AI gateway and admin UI for LLM APIs, in the style of new-api /
OpenRouter. Your apps talk to one gateway with one key using OpenAI, Anthropic Messages, Gemini, Ollama or
OpenAI Responses APIs; upstream channels can speak OpenAI-compatible, native Anthropic Messages or native
Gemini. Vega translates requests, responses and streams in both directions, picks an upstream channel,
fails over when it breaks, counts tokens, prices them and enforces per-key quotas. It ships with a public
site, a customer portal (API keys, billing, vouchers, referrals, playground) and an admin panel.

## Screenshots

Captured from Vega with headless Chromium using fictional demo data (desktop 1440×960, mobile 390×844).
Full gallery: [docs/SCREENSHOTS.md](docs/SCREENSHOTS.md) · Image license: [docs/IMAGE-LICENSES.md](docs/IMAGE-LICENSES.md).

| Public site | Customer portal | Admin panel |
|---|---|---|
| ![Public home page](docs/screenshots/public-home.webp)<br>Home — light theme | ![Customer portal overview](docs/screenshots/portal-overview.webp)<br>Overview | ![Admin dashboard](docs/screenshots/admin-dashboard.webp)<br>Dashboard |
| ![Public chat](docs/screenshots/public-chat.webp)<br>Chat with your own key | ![Customer playground](docs/screenshots/portal-playground.webp)<br>Playground | ![Routing pools](docs/screenshots/admin-pools.webp)<br>Routing pools |
| ![Public home, dark theme](docs/screenshots/public-home-dark.webp)<br>Dark theme | ![Public home, Christmas theme](docs/screenshots/public-home-christmas.webp)<br>Christmas theme | ![Mobile home](docs/screenshots/mobile-home.webp)<br>Mobile (390 px) |

More in the gallery: [public site & auth](docs/SCREENSHOTS.md#public-site) ·
[customer portal](docs/SCREENSHOTS.md#customer-portal) · [admin panel](docs/SCREENSHOTS.md#admin-panel) ·
[mobile](docs/SCREENSHOTS.md#mobile-390844).

## Launch film

https://github.com/user-attachments/assets/73815d06-8956-4b23-bd72-949d5db065d2

A 54-second live capture of Vega on fictional demo data: routing pools, scoped keys, a playground request that
fails over mid-stream, request logs, voucher billing and the customer portal. Every action is a real click,
keystroke and API call; there are no slides.

[Film notes and chapters](docs/LAUNCH-FILM.md) ·
[Cover image](docs/assets/launch-film-cover.jpg) ·
[Release page](https://github.com/Kae1en/vega/releases/tag/launch-film-v2) ·
[Download 1080p MP4](https://github.com/Kae1en/vega/releases/download/launch-film-v2/vega-launch-desktop-1080p.mp4)

## Brand

![Vega brand sheet — logo, lockup, bottom attribution, palette and typography](docs/assets/brand-sheet.webp)

Obsidian black with glowing white eyes: a faceted geometric black raccoon head in a pure black aura on a
black tile, serif wordmark, minimal cybercore surfaces, drifting ambient particles and a quiet bottom
“Powered by Vega” attribution with an icon-only repository link. Logo files, palette, typography and usage rules: [docs/BRAND.md](docs/BRAND.md) ·
Third-party font and icon licenses: [docs/THIRD-PARTY.md](docs/THIRD-PARTY.md).

Stack: FastAPI, SQLAlchemy + SQLite, httpx, Jinja2 templates, vanilla JS. No CDN, no build step. Built and
tested on CPython 3.13+.

Vega is infrastructure, not a framework lock-in. The included technology stack represents the default
implementation. You are free to modify, replace, or extend individual components to suit your infrastructure
and deployment requirements.

The default deployment documented in this README is the officially supported configuration. Changing stack
components does not mean every alternative implementation is officially supported; other architectures are
community-supported.

## Run it

```bash
python -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python run.py
```

Open http://127.0.0.1:8000 — the public site has a home page, a model marketplace (`/models`), a chat with
web search (`/chat`) and API docs (`/docs`). Click **Admin** (or open `/admin`) and sign in. On first start
the admin account is created:

- user `admin`, password printed once in the console and saved to `data/initial_admin_password.txt`
- or set `GATEWAY_ADMIN_USER` / `GATEWAY_ADMIN_PASSWORD` before the first start

Change the password under **Settings**, then delete that file.

On Termux/Android, run `./termux.sh setup` once, then `./termux.sh run` (background on `0.0.0.0:8000`) or
`./termux.sh dev` (foreground on `127.0.0.1:8000`); `./termux.sh stop` stops it. Keep the folder in Termux's
home, not on shared `/sdcard`, because SQLite needs real file locking and `chmod`.

Optional config: copy `.env.example` to `.env` (read at startup, real environment variables win). Never commit
`.env` or `data/`; `data/` holds the SQLite database, `secret.key` and the first-run password file.

## Use it

1. **Channels → Add channel.** Pick a template (OpenAI, Anthropic native, Gemini native, OpenRouter, DeepSeek,
   Groq, Together, Mistral, xAI, Fireworks, Gemini OpenAI-compatible, Moonshot, SiliconFlow, Ollama, LM Studio,
   vLLM or custom). The template fills the base URL and protocol; you can change the protocol between
   OpenAI-compatible, Anthropic Messages and Google Gemini. Paste the provider key, click **Fetch from upstream**
   to import its model list, save. **Test** probes it using the channel's protocol.
2. **API keys → Create key.** The key (`sk-gw-…`) is shown once; only its SHA-256 is stored. Optional USD quota,
   requests-per-minute limit, expiry and a model allow-list.
3. **Models & pricing → Configure model** (USD per 1M tokens) for every model you want billed. No price means
   cost $0. The same dialog sets a **free** flag (always $0, shown as Free in catalogs, usable at $0 balance and
   even when a key's quota is used up), a **context window** (prompt over it gets 400; output is clamped to what is
   left), **max output tokens** (caps or fills `max_tokens` / `max_completion_tokens`), and an optional **custom
   endpoint** base URL + key that routes that model directly, bypassing channels.
4. **Routing pools → New pool** to group models under one public model name. Pick the models in order, choose
   **Failover** (try models top to bottom) or **Load balance** (weighted random pick, the rest stay as failover),
   and optionally mark the pool **Free**. A pool with one model is a simple alias. Callers just use the pool name
   as `"model"`; it appears in `/v1/models`, every model catalog and the playground, and an API key's model
   allow-list can name the pool.
5. Point any supported client at it:

```bash
curl http://127.0.0.1:8000/v1/chat/completions \
  -H "Authorization: Bearer sk-gw-..." -H "Content-Type: application/json" \
  -d '{"model":"gpt-4o-mini","messages":[{"role":"user","content":"Hello"}]}'
# OpenAI SDKs: base_url="http://127.0.0.1:8000/v1", api_key="sk-gw-..."
# Anthropic SDKs: base_url="http://127.0.0.1:8000", x-api-key="sk-gw-..." (POST /v1/messages)
# Gemini SDKs: base_url="http://127.0.0.1:8000", api key via x-goog-api-key (POST /v1beta/models/...:generateContent)
# Ollama: base URL http://127.0.0.1:8000 (POST /api/chat, /api/generate, /api/tags)
```

Inbound endpoints: `GET /v1/models`, `POST /v1/chat/completions` (streaming supported), `POST /v1/completions`,
`POST /v1/embeddings`, `POST /v1/responses`, `POST /v1/search` (web search), `POST /v1/messages` and
`POST /v1/messages/count_tokens` (Anthropic), `GET /v1beta/models` and
`POST /v1beta/models/{model}:generateContent` / `:streamGenerateContent` / `:countTokens` / `:embedContent` /
`:batchEmbedContents` (Gemini), `GET /api/tags`, `POST /api/chat`, `POST /api/generate`, `POST /api/embeddings`
and `POST /api/embed` (Ollama), `GET /healthz` (and `/health`). Keys are accepted as `Authorization: Bearer`,
`x-api-key`, `x-goog-api-key`, `api-key` or the `key` query parameter.

### Playgrounds and public chat

- **Public chat** (`/chat`) — visitors paste their own `sk-gw-…` key, pick a model, and optionally turn on
  **Web search** for answers with cited sources. The key is kept in the browser and sent only to this server.
- **Admin playground** (`/admin/playground`) — chat through the real routing path, logged as `admin-playground`
  and not limited by any key quota or customer balance. Pick a model from the searchable list, choose a
  specific **Serving API** or leave automatic failover on, and adjust system prompt, temperature, max tokens
  and streaming. The response shows which upstream API actually served it.
- **Customer playground** (`/dashboard/playground`) — the same UI for signed-in customers, billed to their
  wallet balance through the routing path.

## Portal sign-in

The customer portal (`/signin`, `/signup`) supports passwords plus three optional methods, each enabled by
setting its environment variables in `.env` (see `.env.example`). Buttons only appear for configured methods.

- **GitHub** — create an OAuth App at <https://github.com/settings/developers>. Set the authorization callback URL
  to `<public URL>/auth/github/callback` and fill `GATEWAY_GITHUB_CLIENT_ID` / `GATEWAY_GITHUB_CLIENT_SECRET`.
  Only a verified GitHub email is accepted, so an unverified address can never take over an existing account.
- **Google** — create a Web application OAuth client at <https://console.cloud.google.com/apis/credentials>. Add
  `<public URL>/auth/google/callback` as an authorized redirect URI and fill `GATEWAY_GOOGLE_CLIENT_ID` /
  `GATEWAY_GOOGLE_CLIENT_SECRET`.
- **Email code (passwordless)** — set `GATEWAY_SMTP_HOST`, SMTP credentials and `GATEWAY_SMTP_FROM`. The sign-in
  page then offers a 6-digit emailed code (expires after `GATEWAY_EMAIL_CODE_TTL_MINUTES`, single use, 5 guesses,
  per-IP send throttle). Existing accounts sign in; a new email creates an account when sign-ups are open.

Set `GATEWAY_PUBLIC_URL` to the address users open in their browser (for example `http://192.168.1.20:8000` or
your HTTPS URL) so callback links are built correctly; it is also used when running behind a reverse proxy. Each
provider also accepts an explicit `GATEWAY_GITHUB_REDIRECT_URI` / `GATEWAY_GOOGLE_REDIRECT_URI`.

Accounts created through GitHub, Google or email codes have no password until they set one under
**Profile → Password** (the current-password field is hidden for those accounts). Under **Profile → Sign-in
methods**, signed-in users can see and connect/disconnect GitHub and Google; disconnecting the last sign-in method
is blocked. Referral links (`?ref=...`) and the welcome bonus apply to accounts created through any method.

## Customer portal and admin panel

Signed-in customers get a dashboard at `/dashboard`:

- **Overview** — balance, 7-day request chart, top models and recent requests.
- **API keys** — create up to 50 keys (`sk-gw-…`, shown once), with optional USD quota, RPM limit, expiry and
  model allow-list; toggle, edit or delete them.
- **Models** — the public model catalog with prices, context/output limits and Free badges.
- **Playground** — chat through the gateway using the customer's balance.
- **Usage** — request history, token/cost breakdown and top models.
- **Billing** — wallet balance, spend by key, transaction ledger and voucher redemption (single-use per
  account, limited total uses).
- **Affiliate** — referral link, referred users and commission history (when enabled in Settings).
- **Status** — model reliability, gateway capacity and provider health.
- **Providers** — configured provider overview.
- **Account** — profile, avatar upload, password and connected sign-in methods.

The admin panel at `/admin` has Dashboard, Channels, API keys, Models & pricing, Routing pools, Logs,
Playground, Vouchers, Affiliates, Users and Settings. Runtime settings cover site name, public/admin languages,
channel auto-disable threshold, log retention, streaming usage injection, sign-up toggle, welcome credit,
affiliate toggle and commission rate.

## Interface languages

The public site, customer portal and sign-in pages can be shown in English (`en`), Korean (`ko`),
Spanish (`es`) or Simplified Chinese (`zh`). The admin panel has its own independent language and never
follows the visitor language cookie.

- **Deployment defaults** — set `GATEWAY_DEFAULT_LANGUAGE` (public site and portal; `en`, `es`, `ko` or
  `zh`) and optionally `GATEWAY_ADMIN_LANGUAGE` (admin panel; empty = same as the default) in `.env`. They
  seed the runtime settings `ui_language` and `admin_language`.
- **Visitor switcher** — the language menu in the public header, portal sidebar and sign-in/sign-up pages
  sets a one-year `gw_lang` cookie for that browser and applies to all public, portal and auth pages. It
  only lists languages that have a catalog in `app/locales/`.
- **Admin panel switcher** — the language menu in the admin sidebar changes the admin panel only (it is
  stored as `admin_language` and ignores `gw_lang`). Under **Settings → Gateway** the admin can change
  both the default public language for visitors without a cookie and the admin-panel language. Saved
  settings live in the database and take precedence over the env defaults.
- **Editing translations** — English source strings are the lookup keys. Each language is one editable
  JSON file, `app/locales/<code>.json`:

```json
{
  "name": "Español",
  "dir": "ltr",
  "strings": {
    "Sign in": "Iniciar sesión",
    "Welcome, {name}": "Bienvenido, {name}"
  }
}
```

Use `{{ _('...') }}` (and `tn('one', 'many', count)`) in Jinja templates, `t('...')` / `tn('one', 'many', n)`
in browser scripts, and `i18n.tr(lang, '...')` in Python for user-facing strings. Keep `{placeholder}` names
exactly as they appear in the English key; missing keys fall back to English. Drop a new `<code>.json` in
`app/locales/` and it appears in every language selector on the next request, with no restart needed.
`app/i18n.py` loads catalogs and registers the Jinja helpers; `app/services/locale.py` resolves the UI and
admin languages.

## How routing works

- A channel serves a model if the model name matches one of its entries. Entries may use wildcards (`gpt-*`).
- Channels are ordered by **priority** (higher first). Inside one priority, order is a weighted random shuffle
  by **weight**, so equal priorities share load and fail over to each other.
- Up to `GATEWAY_MAX_ATTEMPTS` (default 3) channels are tried per request.
- **Model mapping** (`alias=upstream`) rewrites the model name sent to that channel. Pricing and the key's
  allow-list use the name the client sent.
- Failover happens on network errors, timeouts, HTTP 5xx, 401, 403, 404, 408 and 429. Other 4xx answers (for
  example a 400 from a bad request) are returned to the client unchanged and do not trigger a retry.
- If every attempted channel answers with an HTTP error, the last upstream error is passed through. If none could
  be reached, the client gets `502 upstream_unavailable`. A 401/403 from the upstream becomes `502
  upstream_auth_error`, so your key does not look invalid to your client.
- A channel is **auto-disabled** after N consecutive failures (Settings, default 5; 0 turns it off). Re-enable it
  from the Channels page. 401, 403, 408, 5xx and network errors count as failures; 404 and 429 are retried but
  do not count.
- Failover only happens before the first byte of a stream. Once a stream has started it cannot switch channels.
- **Routing pools** resolve a pool name into its member models in order (or weighted-random order for load
  balance). Each member routes like any model: its custom endpoint if set, otherwise its matching channels with
  priority, weight and model mapping. At least one channel per member is tried, up to
  `max(GATEWAY_MAX_ATTEMPTS, member count)` attempts; a member with several channels uses the remaining attempts.
- For a pool, any upstream HTTP error moves on to the next attempt (so a member that rejects a request, e.g. with
  a smaller context window or a provider-specific 400, does not block the rest of the pool). If every member
  fails, the last upstream error is returned. Context-window and output limits are applied per member before each
  attempt, so members can have different limits. A member with no enabled route is skipped.
- Pool names cannot repeat a model name or another pool, and pools cannot be nested. Billing uses the member that
  actually served the request and is logged as `model → member`; the request log keeps the pool name as `model`
  and the served upstream model as `upstream_model`. A pool marked **free**, or whose members are all free, costs
  $0, bypasses the $0-balance/key-quota gates, and shows a Free badge in catalogs.

## Billing and limits

- Tokens come from the upstream `usage` / `usageMetadata` object, translated from every protocol. For streaming
  requests to OpenAI-compatible upstreams the gateway adds `stream_options.include_usage` so the upstream reports
  usage, and drops the extra usage-only chunk unless an OpenAI client asked for it. If an upstream sends no usage,
  tokens are estimated at 4 characters per token and the log row is flagged `estimated` (shown as `~`).
- A stream that the client abandons midway is still logged and billed with what had been streamed.
- Cost = `prompt_tokens × input_price + completion_tokens × output_price` per 1M tokens. A model marked free costs
  $0 regardless of its listed prices.
- Context and max-output limits set on a model apply to every inbound chat dialect (`chat/completions`,
  `completions`, Anthropic Messages, Gemini generateContent, Ollama chat/generate and Responses). Prompt size is
  estimated at roughly 4 characters per token before sending upstream; the context-window budget is shared between
  prompt and completion.
- If a model has a custom endpoint, requests go only to that base URL with the model name unchanged; channels and
  failover are skipped for that model. Without one, routing and failover work as described above.
- Quota is checked before a request starts. A key can overshoot by the cost of requests already in flight.
- The requests-per-minute limit is an in-memory sliding window, per process.

## Configuration

| Variable | Default | Meaning |
|---|---|---|
| `GATEWAY_HOST` / `GATEWAY_PORT` | `127.0.0.1` / `8000` | Bind address. Loopback only by default. |
| `GATEWAY_DATA_DIR` | `./data` | SQLite DB, `secret.key`, first-run password file. |
| `GATEWAY_ADMIN_USER` / `GATEWAY_ADMIN_PASSWORD` | `admin` / generated | First-run admin account only. |
| `GATEWAY_SECRET_KEY` | generated | Session signing key. Persisted to `data/secret.key` if unset. |
| `GATEWAY_COOKIE_SECURE` | `0` | Set `1` when served over HTTPS. |
| `GATEWAY_TRUST_PROXY` | `0` | Set `1` only behind your own reverse proxy (reads `X-Forwarded-For`). |
| `GATEWAY_MAX_ATTEMPTS` | `3` | Channels tried per request. |
| `GATEWAY_MAX_BODY_MB` | `32` | Largest request body, `413` above it. |
| `GATEWAY_CORS_ORIGINS` | empty | Comma-separated origins allowed to call the relay APIs (`/v1`, `/v1beta`, `/api`) from a browser. |
| `GATEWAY_LOG_LEVEL` | `info` | uvicorn log level. |
| `GATEWAY_DATABASE_URL` | SQLite file in the data dir | Only SQLite is tested. |
| `GATEWAY_PUBLIC_URL` | empty | Public base URL used to build OAuth callback links and absolute links (empty = request Host). |
| `GATEWAY_GITHUB_CLIENT_ID` / `GATEWAY_GITHUB_CLIENT_SECRET` | empty | Enable portal "Continue with GitHub". |
| `GATEWAY_GITHUB_REDIRECT_URI` | derived | Optional explicit GitHub callback URL. |
| `GATEWAY_GOOGLE_CLIENT_ID` / `GATEWAY_GOOGLE_CLIENT_SECRET` | empty | Enable portal "Continue with Google". |
| `GATEWAY_GOOGLE_REDIRECT_URI` | derived | Optional explicit Google callback URL. |
| `GATEWAY_SMTP_HOST` / `GATEWAY_SMTP_PORT` | empty / 587 or 465 | SMTP server for email sign-in codes. |
| `GATEWAY_SMTP_SSL` / `GATEWAY_SMTP_TLS` | `0` / `1` | Implicit SSL (port 465) or STARTTLS. |
| `GATEWAY_SMTP_USER` / `GATEWAY_SMTP_PASSWORD` | empty | SMTP credentials (user empty = no AUTH). |
| `GATEWAY_SMTP_FROM` | empty | From address; required with `GATEWAY_SMTP_HOST` to enable email codes. |
| `GATEWAY_SMTP_TIMEOUT` | `15` | SMTP socket timeout in seconds. |
| `GATEWAY_EMAIL_CODE_TTL_MINUTES` | `10` | Lifetime of an emailed sign-in code. |
| `GATEWAY_DEFAULT_LANGUAGE` | `en` | Default language for public site, portal and auth pages (`en`, `es`, `ko`, `zh`). |
| `GATEWAY_ADMIN_LANGUAGE` | same as default | Default language for the admin panel only; independent of the UI language. |

## Deploying

- Run **one worker process**. The rate limiter and login throttle live in memory, so several workers would each
  keep their own counters. SQLite is fine for one process.
- Put it behind a TLS-terminating reverse proxy, then set `GATEWAY_COOKIE_SECURE=1` and set
  `GATEWAY_PUBLIC_URL` to the public origin so OAuth callbacks and links are built correctly. If the proxy
  appends `X-Forwarded-For`, also set `GATEWAY_TRUST_PROXY=1`. For streaming, disable proxy buffering (nginx:
  `proxy_buffering off;`). The gateway already sends `X-Accel-Buffering: no`. HSTS is sent automatically when
  `GATEWAY_COOKIE_SECURE=1` or the request arrives over HTTPS.
- Keep all CSS/JS local (no CDN); the CSP allows only same-origin assets plus per-request script nonces.
- Back up `data/` (the DB, `secret.key` and any runtime files) and treat the backup as a secret. Restore it
  before upgrading if you want a rollback point.
- The default bind address is loopback only. If you use `GATEWAY_HOST=0.0.0.0` on a LAN without TLS, remember
  that admin/portal credentials and session cookies travel in clear text; use HTTPS (or an SSH tunnel) for
  anything beyond local testing.

## Security notes

See [SECURITY.md](SECURITY.md) for the reporting process and deployment checklist. Highlights:

- Upstream provider keys are stored **in clear text** in `data/gateway.db`, because they must be sent upstream.
  The data directory is created `chmod 700`; the DB, `secret.key` and first-run password file are `chmod 600`.
  Treat the data directory and its backups like secrets.
- Client keys are stored as SHA-256 hashes and cannot be recovered.
- Admin passwords are PBKDF2-SHA256 (600k iterations). Failed admin logins are throttled per IP (10 per 10
  minutes); portal logins and email-code sends have their own per-IP throttles. Throttles and API-key RPM limits
  are in memory, so run one worker process.
- Admin and portal sessions are signed cookies (`HttpOnly`, `SameSite=Lax`, `Secure` when
  `GATEWAY_COOKIE_SECURE=1`). Changing the admin password invalidates all other admin sessions. Changing or
  resetting a customer password, or suspending the account, invalidates that customer's existing portal
  sessions. Rotating `GATEWAY_SECRET_KEY` (or deleting `data/secret.key` if you did not set one) signs everyone
  out.
- State-changing requests outside `/v1/*`, `/v1beta/*` and `/api/*` reject a mismatched browser
  `Origin`/`Referer` (CSRF defense on top of `SameSite=Lax`). Pages use a per-request CSP nonce, deny framing
  and object embedding, and load no CDN assets; inline event handlers are not used.
- Request bodies are capped by `GATEWAY_MAX_BODY_MB` on every route, including chunked/streamed uploads.
  Relay routes return their own `413` and log it; other routes are capped before parsing.
- OAuth sign-in fetches provider avatars only from an allow-list of HTTPS provider/avatar hosts, rejects
  credentials/private addresses, and re-validates each redirect.
- Admin-supplied upstream `extra_headers` cannot override gateway-managed headers (`Authorization`, `Host`,
  `Content-Type`, etc.), and header names/values are validated. Upstream errors are truncated in logs.
- The admin can point a channel or custom endpoint at any URL and the **Test / Fetch models** buttons make
  requests from the server. Only give admin access to people you would trust with network access from that
  machine.
- Request logs hold metadata only (who, model, channel, tokens, cost, latency, IP). Prompts and completions are
  not stored. A failed request keeps the first 1000 characters of the upstream's error message.

## Limits

- Upstream protocols: OpenAI-compatible (`/chat/completions`, `/completions`, `/embeddings`), native Anthropic
  Messages (`/messages`) and native Gemini (`:generateContent`, `:generateContent` streaming and embeddings).
  Channels using native protocols do not support every endpoint (for example embeddings on Anthropic).
- Inbound compatibility: Anthropic Messages + count_tokens, Gemini generateContent/stream/countTokens/embeddings,
  Ollama chat/generate/tags/embeddings and OpenAI Responses are translated to chat/completions internally. Count
  token endpoints estimate locally instead of calling upstream.
- Not relayed: images, audio, files, assistants, batch, fine-tuning, moderation and provider-specific endpoints.
- Tables are created with `create_all`. On startup, `app/db.py:migrate_schema()` applies additive column
  additions (new nullable/defaulted columns on existing tables) to older SQLite databases. It does not rewrite
  or drop columns; back up `data/` before upgrading, and use a fresh DB or manual `ALTER TABLE` for changes
  beyond those additive migrations.
- The provider template URLs are the providers' documented OpenAI-compatible base URLs, entered from memory and
  not probed from the build sandbox. Use **Test** with a real key before relying on one.

## Layout

```
run.py                     entry point (uvicorn)
termux.sh                  Termux/Android setup/run/stop helper
app/main.py                app factory, middleware (CSP/CSRF/body cap), first-run admin, log janitor
app/config.py              env + .env loading, secret key handling
app/models.py  db.py       SQLAlchemy models, engine (WAL, busy timeout), additive schema migrations
app/deps.py                admin/portal session validation
app/security.py            password hashing, API key generation, login throttle
app/presets.py             provider templates for the channel form
app/services/relay.py      auth, failover, streaming, usage extraction, playground serving selection
app/services/routing.py    model/pool resolution, priority/weight ordering, playground catalog
app/services/accounting.py request log + atomic token billing + channel health
app/services/pricing.py    cost calculation
app/services/oauth.py      GitHub / Google OAuth helpers, avatar SSRF allow-list
app/services/email_auth.py email sign-in codes + SMTP delivery
app/services/accounts.py   portal account provisioning, linking and method rules
app/services/referrals.py  referral codes and affiliate attribution
app/services/websearch.py  Bing RSS web search
app/services/runtime_settings.py runtime settings stored in the DB
app/services/locale.py     UI vs admin interface-language resolution
app/i18n.py                translation catalog loader, Jinja helpers, JS bundle
app/locales/*.json         editable translations (English source strings are keys)
app/routers/relay_api.py   /v1/*
app/routers/public_api.py  /public/api/* (public web search)
app/routers/admin_api.py   /admin/api/* (JSON)
app/routers/portal_api.py  /account/api/* (JSON)
app/routers/pages.py       public pages, admin login and admin pages
app/routers/portal_pages.py /signin, /signup, OAuth/email auth and /dashboard pages
app/templates/             Jinja2 templates
app/static/                local CSS, fonts, flags, icons and per-page JS
tests/                     self-contained test suites (temp DB, mock OAuth/SMTP)
docs/                      screenshot gallery, brand guide, image and third-party licenses, banner assets
```

## Testing

The repository includes self-contained test suites that use a throwaway SQLite database and local mock
OAuth/SMTP servers. They never touch `data/` or a running server:

```bash
python tests/test_i18n.py
python tests/test_auth.py
python tests/test_security.py
python tests/test_branding.py
python tests/test_compat.py
```

- `tests/test_i18n.py` — catalog coverage, placeholder parity, language switching, cookie behavior and
  admin/portal language independence.
- `tests/test_auth.py` — GitHub/Google OAuth (including avatar handling), email sign-in codes, account
  linking, suspensions, password changes and admin/portal session separation.
- `tests/test_security.py` — security headers and CSP nonces, CSRF origin checks, request body limits
  (declared and chunked), open-redirect rejection, admin/portal session invalidation, upstream header
  validation and relay body caps.
- `tests/test_branding.py` — Apache 2.0 license files, non-removable Vega logo, “Powered by Vega” and
  GitHub repository link in every interface, including after rebranding `site_name`.
- `tests/test_compat.py` — multi-protocol inbound/outbound translation (OpenAI, Anthropic, Gemini, Ollama,
  Responses), streaming, tool calls, usage accounting, auth headers, error shapes and admin protocol fields.

## Verified

Built and run on CPython 3.13+ with the versions in `requirements.txt`. Exercised end to end against mock
OpenAI-compatible upstreams (failover, streaming, usage and cost, quota, rpm limit, auto-disable, client
disconnect mid-stream, body size cap, routing pools, every admin page and API, concurrent load, GitHub/Google
OAuth and email sign-in against local mock endpoints, interface languages including catalog coverage and
placeholder parity, plus multi-protocol inbound/outbound translation against mock OpenAI, Anthropic and Gemini
upstreams) and driven through headless Chromium. **Not** run against the real provider APIs or real
GitHub/Google/SMTP servers.

## License, attribution and contributing

Vega is licensed under the **Apache License 2.0** with **mandatory attribution and brand-retention terms** —
see [LICENSE](LICENSE), [NOTICE](NOTICE) and [ATTRIBUTION.md](ATTRIBUTION.md). The canonical repository is
<https://github.com/Kae1en/vega>.

You may modify, reimplement and rebrand the landing page/product name (`site_name` in Settings). However,
every deployed copy and derivative work must keep the Vega identity visible:

- the **Vega logo** (black raccoon with white eyes mark) next to the product/site name in the top header of
  every page, sidebar and auth card, and in the public footer brand block;
- a minimal bottom attribution area on every page with the **Vega logo**, a visible **“Powered by Vega”**
  link to <https://github.com/Kae1en/vega>, and a repository link (an icon-only GitHub link with an
  accessible label is fine — the repository name need not appear as visible text);
- the `LICENSE`, `NOTICE` and `ATTRIBUTION.md` files and all source notices.

The logo, bottom attribution bar and repository link must not be removed, hidden, obscured or disabled on
mobile or any theme. The app hardcodes the Vega identity (`VEGA_NAME`, `VEGA_REPO_URL` in `app/config.py`)
separately from the editable `site_name` so rebranding the landing page cannot remove it.
`tests/test_branding.py` verifies this on every interface.

Screenshots, banner, brand sheet, launch film cover and logo assets under `docs/` are licensed under the same
Apache 2.0 terms with Vega attribution and brand-retention — see [docs/IMAGE-LICENSES.md](docs/IMAGE-LICENSES.md)
and [docs/BRAND.md](docs/BRAND.md).

Contributions are accepted under the same license and terms. Security reports: [SECURITY.md](SECURITY.md).
Bug reports and feature requests: [open an issue](https://github.com/Kae1en/vega/issues/new/choose).
Development and pull requests: [CONTRIBUTING.md](CONTRIBUTING.md).
