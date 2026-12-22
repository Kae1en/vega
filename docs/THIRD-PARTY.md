# Third-Party Assets

Vega ships with no CDN or build step: every font, icon and image is served locally from `app/static/`.
The project's own brand assets (Vega logo, touch icon, banner, brand sheet, screenshots) are covered
by [`IMAGE-LICENSES.md`](IMAGE-LICENSES.md). The third-party assets below retain their original licenses.

## Fonts — SIL Open Font License 1.1

Bundled as WOFF2 in `app/static/fonts/` with the upstream license texts alongside:

| Font | File | License | Upstream |
|---|---|---|---|
| Space Grotesk | `space-grotesk.woff2` | OFL 1.1 — `OFL-SpaceGrotesk.txt` | <https://github.com/floriankarsten/space-grotesk> |
| JetBrains Mono | `jetbrains-mono.woff2` | OFL 1.1 — `OFL-JetBrainsMono.txt` | <https://github.com/JetBrains/JetBrainsMono> |
| Playfair Display | `playfair-display.woff2` | OFL 1.1 — `OFL-PlayfairDisplay.txt` | <https://github.com/clauseggers/Playfair-Display> |

The files are the `latin` subset variable WOFF2 builds distributed by Google Fonts for those families.
They are used unmodified under the SIL Open Font License, Version 1.1.

## Icons — MIT License

- **Tabler Icons** (<https://github.com/tabler/tabler-icons>), Copyright (c) 2020-2026 Paweł Kuna, MIT License.
- License text: `app/static/icons/LICENSE-Tabler.txt`.
- The outline icons are compiled into the inline SVG symbol sprite `app/templates/_icons.html`
  (`i-*` symbols) and rendered with `<svg><use href="#i-…"/></svg>`. The sprite is local and CSP-safe.

## Flags

Language flag SVGs in `app/static/flags/` are original small vector graphics shipped with Vega.

## Demo imagery

The Vega logo mark (geometric faceted black raccoon head with white eyes and a pure black aura on a black
tile) was generated for this project with an AI image model and is original to the project; it is not derived from
any third-party stock asset. Provider names shown in demo screenshots are trademarks of their respective
owners and are used only for identification.
