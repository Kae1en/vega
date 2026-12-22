# Vega Attribution & Brand-Retention Terms

Vega is licensed under the **Apache License, Version 2.0** subject to the additional conditions in
[`LICENSE`](LICENSE). This document explains how to comply when you modify, self-host, rebrand or
reimplement Vega. The binding terms are in [`LICENSE`](LICENSE) and [`NOTICE`](NOTICE).

## Short version

You **may**:

- modify, extend, self-host and redistribute Vega;
- reimplement it or build a derivative product;
- change the product name shown on the landing page and in the `site_name` setting;
- change colors, layout, features, copy and branding around the required identity;
- show your product/site name as a text-only wordmark in top headers, sidebars and auth cards;
- show the repository link as an icon-only link (for example a GitHub icon with an accessible label),
  without printing the repository name as visible text.

You **must** keep the Vega identity visible:

- **Bottom attribution area on every page** (public site, chat, docs, models, sign-in/sign-up, customer
  portal, admin panel): the **Vega logo** (four-point star and orbital-ring mark), a visible **“Powered by
  Vega”** link to <https://github.com/Kae1en/vega>, and a repository link to
  <https://github.com/Kae1en/vega> (the “Powered by Vega” link itself can serve as the repository link; the
  icon-only link is additional).
- **Public footer brand block**: the Vega logo beside the product/site name in the public site footer.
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
- Vega logo mark partial: `app/templates/_vega_mark.html` and `app/static/img/vega-logo.png`
  (favicon `app/static/img/vega-favicon.png`, touch icon `app/static/img/vega-touch-icon.png`).
  The logo appears only in the public footer brand block and the bottom attribution bar — top headers,
  sidebars and auth cards use a text-only wordmark.
- Bottom attribution partial: `app/templates/_vega_attrib.html` (minimal “Powered by Vega” link + logo mark,
  plus an icon-only repository link).
- Included at the bottom of every base layout: `public_base.html` (public footer), `portal_base.html`
  and `base.html` (`.app-foot` below page content), `portal_auth_base.html` and `login.html` (`.auth-foot`).
- The editable `site_name` setting changes your product name only; the logo, attribution and repository
  links are fixed and are not tied to `site_name`.
- `tests/test_branding.py` checks that the required identity stays visible even after `site_name` is changed.

## Example markup

```html
<!-- Public footer brand block: your name with the Vega logo mark -->
<a class="brand" href="/">
  <span class="brand-mark vega-mark" aria-hidden="true">
    <img class="vega-mark-img" src="/static/img/vega-logo.png" alt="" width="64" height="64">
  </span>
  <span>Your Product Name</span>
</a>

<!-- Bottom of every page: minimal attribution + icon-only repository link -->
<div class="vega-attrib-bar">
  <a class="vega-attrib" href="https://github.com/Kae1en/vega" target="_blank" rel="noopener noreferrer"
     aria-label="Powered by Vega">
    <img class="vega-attrib-mark" src="/static/img/vega-logo.png" alt="" width="20" height="20">
    <span class="vega-attrib-text">Powered by <strong>Vega</strong></span>
  </a>
  <a class="vega-gh-link" href="https://github.com/Kae1en/vega" target="_blank" rel="noopener noreferrer"
     aria-label="Vega repository" title="Vega repository">
    <!-- GitHub icon -->
  </a>
</div>
```

## If you reimplement or rebrand

The terms apply to the resulting product and interfaces if it uses Vega's code, templates, styles or
substantial portions of them — even if the codebase or brand name is changed. Keep the minimal “Powered by
Vega” attribution (with the Vega logo mark and repository link) at the bottom of every page, and keep the
logo in the public footer brand block.

The same terms cover the screenshots, banner and documentation images under `docs/`; see
[`docs/IMAGE-LICENSES.md`](docs/IMAGE-LICENSES.md) for image-specific details.

## Enforcement

Violations terminate your rights under the Apache License, Version 2.0 for the Software and any derivative
work, in addition to any other remedy available to the copyright holders. Rights may be reinstated only by
written permission from the copyright holders or by fully curing the violation.

If you see a deployment that removed or hid the Vega attribution, please report it through the repository's
issue tracker or security contact.
