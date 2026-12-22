# Vega Brand

![Vega brand sheet — logo, lockup, bottom attribution, palette and typography](assets/brand-sheet.webp)

Vega's identity is **obsidian black with glowing white eyes**: a sleek, faceted **black raccoon** head
built from sharp geometric planes inside a pure black aura — only the bright white eyes and subtle charcoal
mask markings catch the light on a full-bleed black rounded-square tile, paired with a serif wordmark. The mark stays identical across light,
dark and Christmas themes, while the surrounding interface uses a minimalistic cybercore language: thin
grids, soft aurora light, glass surfaces, monospace labels and quiet microanimations.

## Logo files

| File | Use |
|---|---|
| [`app/static/img/vega-logo.png`](../app/static/img/vega-logo.png) | Primary logo mark, 256×256 PNG. Geometric faceted black raccoon head in a pure black aura, with glowing white eyes and subtle charcoal mask facets on a full-bleed black rounded-square tile. No letters, no text, no wings. |
| [`app/static/img/vega-favicon.png`](../app/static/img/vega-favicon.png) | 64×64 browser favicon PNG. |
| [`app/static/img/vega-touch-icon.png`](../app/static/img/vega-touch-icon.png) | 180×180 Apple touch icon on obsidian `#070516`. |
| [`docs/assets/vega-logo.png`](assets/vega-logo.png) | 512×512 copy of the primary logo for docs, banner and README use. |
| [`docs/assets/banner.webp`](assets/banner.webp) | 1280×640 repository banner. |
| [`docs/assets/brand-sheet.webp`](assets/brand-sheet.webp) | 1280×920 brand sheet (this page). |

Clear space: keep at least half the tile's corner radius (roughly 8 px at 64 px) clear on all sides.
Minimum sizes: 16 px for the favicon, 18 px in the attribution bar, 28 px in the public footer brand block.
Do not recolor, rotate, trace, outline, crop or add effects inside the tile; use the PNG files as supplied
with CSS `border-radius` and a soft drop shadow only.

## Lockup and wordmark

- **Mark + serif wordmark.** The logo tile sits to the left of the product or site name in every top
  header, sidebar and auth card, and in the public footer brand block. On hover the mark lifts and tilts
  by a degree or two.
- **Wordmark stack:** `"Playfair Display", "Didot", "Bodoni MT", "Iowan Old Style", "Palatino Linotype", Georgia, "Times New Roman", serif` (CSS variable `--brand-serif`), weight 700, near-zero tracking.
- **Interface typography (self-hosted, OFL 1.1):** **Space Grotesk** for UI and display headings, **JetBrains Mono** for code, keys and small labels, **Playfair Display** for the wordmark and Christmas display type. Fonts are bundled in `app/static/fonts/` with their OFL license texts; there is no CDN or build step.
- **Icons (self-hosted, MIT):** the SVG symbol sprite in `app/templates/_icons.html` is built from **Tabler Icons** (`app/static/icons/LICENSE-Tabler.txt`). Attribution details are in [`THIRD-PARTY.md`](THIRD-PARTY.md).
- **Rebranding:** the editable `site_name` setting changes only the wordmark text. The Vega mark, bottom
  “Powered by Vega” attribution and repository link are fixed (`VEGA_NAME`, `VEGA_REPO_URL` in `app/config.py`).

## Palette

| Token | Hex | Role |
|---|---|---|
| Obsidian | `#070516` | Dark surfaces, sidebar, public footer background |
| Black | `#000000` | Logo tile, raccoon silhouette and pure black aura |
| Amethyst | `#2C1C86` | Deep indigo depth, dark accent |
| Vega Indigo | `#5B5BF0` | Primary accent, focus rings, links, ring start |
| Cyber Cyan | `#22D3EE` | Secondary highlight, gradient tails, ring end, aurora glow |
| Champagne | `#F4D88A` | Warm highlights, Christmas and holiday accents |
| Antique Gold | `#C9963A` | Christmas borders and wordmark accent |
| Platinum | `#F4F6FF` | Light text on dark surfaces |

The logo itself is pure black with white (`#FFFFFF`) eyes and faint charcoal mask markings. The surrounding
interface uses the violet-to-cyan accent gradient and the Christmas theme swaps to a winter-lodge palette
(pine `#2C6353`, cranberry `#9E2B33`, antique gold `#B8912F`) while keeping the same logo mark and bottom
attribution bar.

## Minimal bottom attribution

Attribution is intentionally quiet and lives **only at the bottom of each page**:

- a compact rounded bar with the 20 px logo mark, `Powered by` + serif **Vega** (`Powered by Vega`, linked
  to the repository), and an **icon-only GitHub link** (no repository name or URL text) with an accessible
  label and tooltip;
- placed at the bottom of the public footer, below portal/admin content (`.app-foot`), and at the bottom of
  every auth page (`.auth-foot`);
- top headers, sidebars and auth cards carry the Vega logo mark next to the site name — no top attribution
  plaque.

- **Always include the partial** `app/templates/_vega_attrib.html` at the bottom of every page; never
  hand-write or restyle the attribution bar.
- **Keep both links** pointing to <https://github.com/Kae1en/vega>. The repository link is icon-only by
  design; the visible text “Powered by Vega” is still present and linked.
- **Themes:** the bar uses theme surface variables on light, dark and Christmas; it is never hidden, faded,
  clipped or moved off-screen.
- **Responsive:** the bar is compact by default and wraps cleanly at 320 px.

### Do / Don't

| Do | Don't |
|---|---|
| Use the logo PNG at its natural aspect ratio. | Recolor, trace, stretch or add a drop shadow inside the tile. |
| Keep the logo beside the product name in every top header, sidebar and auth card. | Replace the logo with text, an emoji or a plain letter. |
| Keep the logo in the bottom attribution bar and public footer brand block. | Hide the logo only at the bottom or remove it from the top header. |
| Keep the bottom “Powered by Vega” bar and icon-only repo link visible. | Hide, shrink to unreadable, truncate or unlink the attribution. |
| Let `site_name` change the wordmark. | Let rebranding remove the Vega mark or repo link. |
| Use the palette and microanimations above for new UI. | Add heavy motion that ignores `prefers-reduced-motion`. |

## Motion

Microanimations are subtle and purposeful: an animated hero gradient, drifting aurora, pulsing status and
“Free” dots, button sheen, nav underline sweep, card lift, theme-icon pop, scroll reveal for below-the-fold
blocks, and a status ring. All motion is disabled or reduced under `prefers-reduced-motion: reduce`.

## License

The brand assets are part of Vega and are licensed under the **Apache License, Version 2.0** subject to the
**Vega Additional Attribution and Brand-Retention Terms** in [`LICENSE`](../LICENSE); see also
[`NOTICE`](../NOTICE), [`ATTRIBUTION.md`](../ATTRIBUTION.md), [`THIRD-PARTY.md`](THIRD-PARTY.md) and
[`IMAGE-LICENSES.md`](IMAGE-LICENSES.md).
