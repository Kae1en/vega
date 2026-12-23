# Image and Screenshot Licenses

This file covers every image under `docs/` and every Vega brand asset used in `README.md`,
`docs/SCREENSHOTS.md`, `docs/BRAND.md` and the repository documentation:

- the banner (`docs/assets/banner.webp`);
- the brand sheet (`docs/assets/brand-sheet.webp`) and the standalone logo (`docs/assets/vega-logo.png`);
- the launch film cover (`docs/assets/launch-film-cover.jpg`);
- the app logo, favicon and touch icon (`app/static/img/vega-logo.png`, `app/static/img/vega-favicon.png`,
  `app/static/img/vega-touch-icon.png`);
- all screenshots in `docs/screenshots/*.webp`.

## License

Copyright © 2026 Vega contributors. Project repository: <https://github.com/Kae1en/vega>.

The banner, brand sheet, launch film cover, Vega logo and touch icon, and screenshots are part of the Vega
project and are licensed under the **Apache License, Version 2.0** subject to the **Vega Additional Attribution and
Brand-Retention Terms** in [`LICENSE`](../LICENSE) (see also [`NOTICE`](../NOTICE) and
[`ATTRIBUTION.md`](../ATTRIBUTION.md)). The same terms as the source code apply:

- **You may** copy, share, adapt, crop or embed these images in documentation, articles, talks and forks, as
  long as you keep the Vega attribution described below. You may display the unmodified Vega logo to credit
  or link to the Vega project.
- **You must** keep the Vega name visible, keep any "Powered by Vega" attribution shown in the image intact,
  and credit the project with a link to <https://github.com/Kae1en/vega> (for example "Screenshots from Vega,
  Apache 2.0 with Vega attribution terms").
- **You must not** remove, obscure, crop out, recolor or cover the Vega logo, the bottom "Powered by Vega"
  attribution or the repository link, and you must not use the images or Vega marks to brand a different
  product or to suggest endorsement, partnership or affiliation without written permission.

## What the screenshots show

- All users, names, balances, API keys, channels, logs, requests, vouchers and balances are **fictional demo
  data** from a local demo database and a local mock OpenAI-compatible upstream.
- No real customer data, secrets, API keys or credentials are shown. API keys are truncated (`sk-gw-…`) or
  demo-only placeholder strings; connection URLs point to `127.0.0.1:8000`.
- The screenshots were captured from Vega 1.14.0 with headless Chromium at 1440×960 (desktop, 1×) and
  390×844 (mobile, 2×), then converted to WebP. The banner is a Chromium-rendered 1280×640 composition and
  the brand sheet a 1280×920 composition, both built from the Vega logo, the same demo screenshots and the
  minimal bottom “Powered by Vega” attribution.
- The launch film and its cover (`docs/assets/launch-film-cover.jpg`) were captured from the same isolated
  demo on fictional data; its chapters, sound and assets are described in [`LAUNCH-FILM.md`](LAUNCH-FILM.md).

## Third-party names, trademarks, fonts and icons

Provider and platform names that appear in the screenshots or banner (for example OpenAI, Anthropic, Google
Gemini, DeepSeek, Groq, Mistral, Ollama, OpenRouter, GitHub, Google) are trademarks of their respective owners.
They are used only for identification of compatible services; no affiliation, sponsorship or endorsement is
implied. No third-party provider logos or stock images are included; model and provider badges are letter
avatars or text labels rendered by Vega.

UI icons use **Tabler Icons** (MIT) compiled into the local sprite `app/templates/_icons.html`; fonts are
self-hosted **Space Grotesk**, **JetBrains Mono** and **Playfair Display** under the SIL Open Font License
1.1. Full attribution and license texts are in [`THIRD-PARTY.md`](THIRD-PARTY.md) and
`app/static/fonts/OFL-*.txt` / `app/static/icons/LICENSE-Tabler.txt`. Language flags in `app/static/flags/`
are original SVG graphics shipped with the project.

## Questions

For permission requests or questions about image use, open an issue at
<https://github.com/Kae1en/vega/issues>.
