# Vega Brand

![Vega brand sheet — logo, lockup, attribution plaque, palette and typography](assets/brand-sheet.webp)

Vega's identity is **obsidian, amethyst and champagne gold**: a jewel-tile faceted **V** crowned by the
four-point Vega star. The mark stays identical across light, dark and Christmas themes so the brand reads
as one precious object, while the surrounding surfaces adapt.

## Logo files

| File | Use |
|---|---|
| [`app/static/img/vega-logo.svg`](../app/static/img/vega-logo.svg) | Primary logo, 64×64 viewBox. Rounded jewel tile, platinum left arm + champagne-gold right arm, gold bezel, orbit line and Vega star. |
| [`app/static/img/vega-touch-icon.png`](../app/static/img/vega-touch-icon.png) | 180×180 Apple touch icon on obsidian `#070516`. |
| [`docs/assets/vega-logo.svg`](assets/vega-logo.svg) | Copy of the primary logo for docs, banner and README use. |
| [`docs/assets/banner.webp`](assets/banner.webp) | 1280×640 repository banner. |
| [`docs/assets/brand-sheet.webp`](assets/brand-sheet.webp) | 1280×920 brand sheet (this page). |

Clear space: keep at least half the tile's corner radius (roughly 8 px at 64 px) clear on all sides.
Minimum sizes: 16 px for the favicon/tab mark, 20 px for the attribution plaque, 28 px in a header lockup.
Do not recolor, rotate, outline, crop, add effects to or rebuild the mark; the gradient IDs live in the SVG
and the app includes it via `<img>` so multiple instances never collide.

## Lockup and wordmark

- **Mark + serif wordmark.** The logo tile sits to the left of the product or site name in the header.
- **Wordmark stack:** `"Playfair Display", "Didot", "Bodoni MT", "Iowan Old Style", "Palatino Linotype", Georgia, "Times New Roman", serif` (CSS variable `--brand-serif`), weight 700, near-zero tracking.
- **Rebranding:** the editable `site_name` setting changes only the wordmark text. The Vega mark, “Powered by Vega” plaque and repository link are fixed (`VEGA_NAME`, `VEGA_REPO_URL` in `app/config.py`).
- **Interface:** system sans stack with tight tracking on display headings; **code/keys:** system monospace.

## Palette

| Token | Hex | Role |
|---|---|---|
| Obsidian | `#070516` | Jewel tile base, dark surfaces, plaque fill |
| Amethyst | `#2C1C86` | Jewel tile depth, plaque gradient end |
| Vega Indigo | `#5B5BF0` | Primary accent, focus rings, links |
| Platinum | `#F4F6FF` | Left V arm, light text on dark |
| Champagne | `#F4D88A` | Right V arm highlight, gold text gradient |
| Antique Gold | `#C9963A` | Bezel, borders, plaque rim |

Gold gradient stops used on rims and serif gold text: `#fff8dc → #efd287 → #c08c34 → #f7e3a6 → #b07d26`.
The Christmas theme swaps the plaque and sidebar fill to pine green (`#24584a → #1b463a → #123128`) while
keeping the same gold rim, logo and typography.

## “Powered by Vega” attribution plaque

The plaque is a rounded obsidian-to-amethyst pill with a multi-stop gold bezel, a 21 px logo tile, small-caps
`POWERED BY`, a serif gold-gradient `VEGA` and the gold GitHub mark. On hover a soft shine sweeps across it.

- **Always include the partial** `app/templates/_vega_attrib.html`; never hand-write or restyle the plaque.
- **Keep it a link** to <https://github.com/Kae1en/vega> with visible text `Powered by Vega` and the logo.
- **Placement:** top header of every page (public site, chat, docs, models, sign-in/sign-up, portal, admin).
  The public footer adds a smaller logo + `Powered by Vega` link; admin and portal sidebars carry a gold-framed
  `Powered by Vega · GitHub` plaque.
- **Responsive:** below 920 px the plaque tightens (GitHub icon hidden, smaller logo/type); below 520 px the
  logo and wordmark compact; below 340 px the site name hides so the mark and plaque stay readable at 320 px.
  It is never hidden, faded, clipped or moved off-screen.
- **Themes:** one plaque on light and dark; pine-green variant on Christmas.

### Do / Don't

| Do | Don't |
|---|---|
| Use the SVG at its natural aspect ratio. | Recolor, trace, stretch or add a drop-shadow inside the tile. |
| Keep the logo beside the product name in every top header. | Replace the logo with text, an emoji or a plain letter. |
| Keep the full “Powered by Vega” plaque visible and linked. | Hide, shrink to unreadable, truncate or unlink the plaque. |
| Let `site_name` change the wordmark. | Let rebranding remove the Vega mark or repo link. |
| Use the palette above for new brand-adjacent UI. | Introduce competing accent colors around the plaque. |

## License

The brand assets are part of Vega and are licensed under the **Apache License, Version 2.0** subject to the
**Vega Additional Attribution and Brand-Retention Terms** in [`LICENSE`](../LICENSE); see also
[`NOTICE`](../NOTICE), [`ATTRIBUTION.md`](../ATTRIBUTION.md) and [`IMAGE-LICENSES.md`](IMAGE-LICENSES.md).
