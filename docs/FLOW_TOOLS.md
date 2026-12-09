# Flow Tools (`gflow apps`)

> Fork addition (AppleFE/gflow-cli, branch `mvc/new-models`). Upstream has no Flow Tools
> surface as of v0.116.0.

Flow Tools are Google-authored mini-apps that run inside a Flow project at
`flow.google.com/project/<project>/tool/<tool>?mode=APP`. The Nano Banana 3 set does things the
generation endpoints do not expose: layer extraction, object cutouts, stickers on a transparent
background and layered SVGs. `gflow apps` drives four of them once per call and saves the result
locally.

| Command | Tool | Input | Output | Measured |
|---|---|---|---|---|
| `gflow apps extract IMAGE --out-dir DIR` | Image Extract | image file | one PNG per layer (alpha), a repainted background JPEG, `manifest.json` | ~85 s |
| `gflow apps cutout IMAGE [--object NAME] --out-file F.png` | Collage, Cut Out | image file, optional object name | transparent PNG of the object | ~40 s |
| `gflow apps sticker PROMPT [--style S] --out-file F.png` | Sticker Maker | prompt | transparent PNG with a die-cut border | ~35 s |
| `gflow apps svg PROMPT --out-file F.svg` | SVG Editor | prompt | SVG with live `<text>` and one `<image>` per picture layer | ~70 s |
| `gflow apps list` | - | - | the registry, including the tools that are Flow-UI only | instant |

All commands take `--project` (default: the `GFLOW_CLI_PROJECT` pin, else a project titled
"gflow apps" is created), `--profile`, `--timeout`, `--browser-visibility` and `--json`.
Times were measured on 2026-12-10, macOS, headless Chrome, a Google AI Pro account.

## What to know before using them

- **No credits.** Every run above left the account's credit balance unchanged. Tools draw on the
  per-model daily image quota instead.
- **The profile is busy for the whole run.** A tool run holds the profile lease for 30 to 90
  seconds. A second gflow process on the same profile fails at once with exit 11 unless
  `GFLOW_CLI_LEASE_WAIT_SECONDS` is set (for example `180`), which makes it wait its turn.
- **Results are also kept by Flow.** Each tool saves its session in the project, and uploads
  land in the project's library. Use a dedicated project if that matters.
- **Layer scale.** Image Extract works on a copy whose long edge is 1200 px. `manifest.json`
  gives that canvas size and each layer's top-left position on it, back to front (`z` 0 is the
  background), so the layers recompose with plain overlays.
- **SVG layers are rasters.** The SVG has real `<text>` elements (fonts are loaded from Google
  Fonts by `@import`), but picture layers are embedded PNGs, not vector paths. Files are large
  (15 to 25 MB).
- **Watermark.** Outputs carry Gemini's sparkle mark in a corner, transparent ones included.
- **Selectors are English.** The tool frame is English whatever the account's locale is; the
  recipes never click the localized host page by text. A label Google renames surfaces as
  `UiSelectorDriftError` (exit 23).
- **Stale sessions.** A tool restores its previous session when it opens. Every recipe records
  what is on screen first and waits for something new, so an earlier result is never returned
  as this run's.

## Not automated

These work in the Flow UI and are listed by `gflow apps list`, but they are interactive by
design and have no command: Parallax Poster, Blueprint Editor, Image Brush, Form Fill. The same
goes for the in-project image editor (object detection, per-object recolour, background removal
and extraction with a change queue) and for the SVG Editor's image-to-SVG split.

## Tests

`tests/cli/test_flow_apps.py` covers the registry, the manifest, the data-URL and SVG helpers and
the command surface. The Playwright recipes in `flow_apps_driver.py` are measured live only; they
have no offline test.
