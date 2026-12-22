# Vega Attribution & Brand-Retention Terms

Vega is licensed under the **Apache License, Version 2.0** subject to the additional conditions in
[`LICENSE`](LICENSE). This document explains how to comply when you modify, self-host, rebrand or
reimplement Vega. The binding terms are in [`LICENSE`](LICENSE) and [`NOTICE`](NOTICE).

## Short version

You **may**:

- modify, extend, self-host and redistribute Vega;
- reimplement it or build a derivative product;
- change the product name shown on the landing page and in the `site_name` setting;
- change colors, layout, features, copy and branding around the required identity.

You **must** keep the Vega identity visible:

- **Top header on every page** (public site, chat, docs, models, sign-in/sign-up, customer portal, admin
  panel): the **Vega logo** next to your product/site name, and a visible **“Powered by Vega”** link to
  <https://github.com/Kae1en/vega>.
- **Public footer** (or equivalent attribution area): a visible link to
  <https://github.com/Kae1en/vega>.
- **Files**: keep `LICENSE`, `NOTICE` and `ATTRIBUTION.md`, plus all copyright and license notices in source
  files and the Vega attribution markup in templates/components.

You **must not**:

- remove, hide, obscure, cover, disable, truncate or make unreadable the Vega logo, “Powered by Vega”
  attribution or repository link;
- hide them with CSS (`display:none`, `visibility:hidden`, `opacity:0`, zero size, clipping, off-screen
  positioning, etc.), remove them from the DOM, or replace the link with unlinked text or an image;
- omit them on mobile, narrow screens, alternate themes, or any page type;
- point the repository link somewhere other than the original Vega repository.

## Where this lives in the code

- Brand identity constants: `VEGA_NAME` and `VEGA_REPO_URL` in `app/config.py`.
- Vega logo mark partial: `app/templates/_vega_mark.html` and `app/static/img/vega-logo.svg`.
- Attribution pill partial: `app/templates/_vega_attrib.html`.
- Used in every base layout: `public_base.html`, `portal_base.html`, `base.html` (admin),
  `portal_auth_base.html`, `login.html`, and the shared `_app_topbar.html`.
- The editable `site_name` setting changes your product name only; the logo, attribution pill and
  repository link are fixed and are not tied to `site_name`.
- `tests/test_branding.py` checks that the required identity stays visible even after `site_name` is changed.

## Example markup

```html
<!-- Top header: your name with the Vega logo, plus the required attribution -->
<a class="brand" href="/">
  <!-- Vega logo/mark -->
  <span class="brand-mark vega-mark" aria-hidden="true"><!-- stylized V mark --></span>
  <span>Your Product Name</span>
</a>
<a class="vega-attrib" href="https://github.com/Kae1en/vega" target="_blank" rel="noopener noreferrer">
  Powered by <strong>Vega</strong>
</a>
```

## If you reimplement or rebrand

The terms apply to the resulting product and interfaces if it uses Vega's code, templates, styles or
substantial portions of them — even if the codebase or brand name is changed. Add the Vega logo,
“Powered by Vega” link and repository link to the top header of every page, and link the repository in the
public footer.

The same terms cover the screenshots, banner and documentation images under `docs/`; see
[`docs/IMAGE-LICENSES.md`](docs/IMAGE-LICENSES.md) for image-specific details.

## Enforcement

Violations terminate your rights under the Apache License, Version 2.0 for the Software and any derivative
work, in addition to any other remedy available to the copyright holders. Rights may be reinstated only by
written permission from the copyright holders or by fully curing the violation.

If you see a deployment that removed or hid the Vega attribution, please report it through the repository's
issue tracker or security contact.
