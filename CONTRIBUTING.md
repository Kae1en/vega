# Contributing

Thanks for helping improve Vega. Bug reports, documentation fixes, translations and focused pull requests are
all welcome.

## Issues and feature requests

Use the repository issue forms for [bug reports](https://github.com/Kae1en/vega/issues/new?template=bug_report.yml)
and [feature requests](https://github.com/Kae1en/vega/issues/new?template=feature_request.yml). Search existing
issues first and include the Vega version, deployment details, reproduction steps and redacted logs. Never paste
API keys, passwords, cookies, `.env` values or database/customer data. For security problems, follow
[SECURITY.md](SECURITY.md) instead of opening a public issue.

## Development setup

Vega is built and tested on CPython 3.13+ with the versions in `requirements.txt`.

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env               # optional; real environment variables win
python run.py
```

On Termux/Android, use `./termux.sh setup` once, then `./termux.sh run` or `./termux.sh dev` (see the
README). Do not keep the project in shared `/sdcard`: SQLite needs real file locking and `chmod`.

The app creates `data/` on first start. Never commit `.env`, `data/`, database files, backups, logs or real
API keys/passwords. The checked-in `.env.example` must keep all secrets empty.

## Tests

The test suites use a throwaway SQLite database and local mock OAuth/SMTP servers. They never touch `data/` or
the live server:

```bash
python tests/test_i18n.py
python tests/test_auth.py
python tests/test_security.py
python tests/test_branding.py
```

Run all four before opening a pull request. If you add a user-facing string:

- add it to templates with `{{ _('...') }}` or to JS with `t('...')` / `tn(...)`;
- add translations for every catalog in `app/locales/` (`es.json`, `ko.json`, `zh.json`), keeping
  `{placeholder}` names identical;
- run `python tests/test_i18n.py` to catch missing keys, placeholder mismatches and untranslated literals.

## Coding guidelines

- Match the existing style: small focused functions, type hints where the surrounding file uses them, no new
  runtime dependencies without discussion.
- Keep all assets local. Do not add CDN fonts, scripts or styles; inline `<script>` blocks need the
  `nonce="{{ csp_nonce }}"` attribute and inline event handlers (`onclick=`, `onchange=`, ...) are blocked by
  the CSP. Use `data-*` attributes and delegated listeners in `app/static/js/`.
- Never interpolate untrusted values into `innerHTML` or template literals without `GW.esc(...)`; prefer
  `textContent`.
- Preserve the separation between admin (`/admin`, session keys `uid`/`user`) and customer portal
  (`/dashboard`, session keys `portal_*`) authentication and languages.
- Any change that affects routing, billing, auth, OAuth/email sign-in, pools, playground catalogs or security
  headers should include a test or an update to an existing test.
- Do not remove, hide or rebrand the Vega logo, the minimal bottom “Powered by Vega” attribution or the
  icon-only GitHub repository link in `_vega_mark.html`, `_vega_attrib.html` or any base layout.
  `site_name` may change, but the Vega mark must stay visible in the top header of every page and the
  attribution bar at the bottom of every page. Keep fonts and icons local (`app/static/`). See
  [ATTRIBUTION.md](ATTRIBUTION.md) and [docs/BRAND.md](docs/BRAND.md).
- Do not weaken security defaults to make a local test pass. Local/LAN upstream URLs are allowed for channels
  and custom endpoints because admins configure them; provider-controlled fetches (OAuth avatars) must stay
  allow-listed.

## Pull requests

1. Keep each PR focused on one problem and describe the behavior change.
2. Mention the tests you ran and any manual checks.
3. Update `README.md` / `.env.example` when you add or change configuration.
4. For security issues, follow [SECURITY.md](SECURITY.md) instead of opening a public PR with exploit details.

By contributing, you agree that your contributions are licensed under the Apache License, Version 2.0 with
the Vega Additional Attribution and Brand-Retention Terms in [LICENSE](LICENSE), and that you will preserve
the attribution requirements in [NOTICE](NOTICE) and [ATTRIBUTION.md](ATTRIBUTION.md).
