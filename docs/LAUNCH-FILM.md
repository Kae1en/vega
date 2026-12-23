# Launch film

[![Vega launch film cover](assets/launch-film-cover.jpg)](https://github.com/Kae1en/vega/releases/tag/launch-film-v2)

A 54-second live product film for Vega, captured frame by frame (30 fps) from the running demo gateway seeded
with fictional data. Every click, keystroke, API request, failover, streamed token and database write is real;
nothing is a static slide.

- **Watch:** [vega-launch-desktop-1080p.mp4](https://github.com/Kae1en/vega/releases/download/launch-film-v2/vega-launch-desktop-1080p.mp4)
  — 1920×1080, 30 fps, 54 s, H.264 High@4.2 (yuv420p, BT.709) + AAC-LC 48 kHz stereo, 36.2 MiB.
- **Cover:** [vega-launch-desktop-cover.jpg](https://github.com/Kae1en/vega/releases/download/launch-film-v2/vega-launch-desktop-cover.jpg)
  — 1920×1080 (also in [`assets/launch-film-cover.jpg`](assets/launch-film-cover.jpg)).
- **Release:** [launch-film-v2](https://github.com/Kae1en/vega/releases/tag/launch-film-v2).

## Chapters

| Time | Scene | What is live on screen |
|---|---|---|
| 0.00–4.30 | Intro | Vega mark, wordmark, "Every model. One API." and feature chips |
| 4.30–10.2 | Dashboard | Overview, traffic, spend, latency and channel health |
| 10.2–16.8 | Routing pools | `smart-chat` pool rows; Edit pool dialog with ordered failover members |
| 16.8–22.7 | API keys | Create key dialog (budget, RPM, expiry, model allow-list); key created and copied |
| 22.7–23.7 | Transition | → User portal |
| 23.7–28.1 | Portal overview | Maya Chen's workspace: balance, usage, keys and recent requests |
| 28.1–37.2 | Playground | Pick `smart-chat`, send a prompt; the first provider returns 503, Vega retries mid-request and streams the answer from Anthropic via OpenRouter |
| 37.2–38.2 | Transition | → Request logs |
| 38.2–43.1 | Request logs | Retried request (`×2`), 15/161 tokens, 2,600 ms; expanded row with channel detail |
| 43.1–44.0 | Transition | → Billing |
| 44.0–47.9 | Billing | Redeem `VEGA-LAUNCH-25`: balance $64.68 → $89.68, toast and ledger credit row |
| 47.9–54.0 | Outro | Vega, "Every model. One API.", `github.com/Kae1en/vega` and Star CTA |

## Sound

The soundtrack is original and synthesized for the film: a restrained synth score (pad, sub bass, mallet,
arpeggio, strings, light percussion and reverb), a continuous low-level ambience bed, normalised voiceover
lines, and UI sound effects timed from the capture event list — 22 click transients, 108 typing ticks, four
transition whooshes, five chimes and five impacts/risers. The master measures −14.0 LUFS integrated with a
−1.6 dBFS true peak (LRA 1.5 LU).

## Demo data and license

All people, balances, API keys, channels, requests, vouchers and upstream responses shown in the film are
**fictional demo data** from an isolated local database and a local mock upstream; no production data,
credentials or customer information appears. Provider and platform names are trademarks of their respective
owners and are used only to identify compatible services.

The film and its cover are part of the Vega project documentation. The cover under `docs/assets/` is licensed
under the same Apache License 2.0 terms with Vega attribution and brand-retention as the other docs images —
see [IMAGE-LICENSES.md](IMAGE-LICENSES.md), [`LICENSE`](../LICENSE) and [`TRADEMARKS.md`](../TRADEMARKS.md).
