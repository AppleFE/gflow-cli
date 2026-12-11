# Flow Tools (`gflow apps`)

> Fork addition ([AppleFE/gflow-cli](https://github.com/AppleFE/gflow-cli), branch `develop`).
> Upstream and the PyPI package do not have `gflow apps`.

## Install this fork

```bash
uv tool install --force --with playwright==1.65.3 "git+https://github.com/AppleFE/gflow-cli@develop"
# once per machine; needs uv, Google Chrome and a display for the sign-in
uv tool run --from playwright==1.65.3 playwright install chromium   # ~150 MB
gflow auth login --browser chrome                                   # the Google account that has Flow
gflow apps list
```

- Run the same install command again to update. `gflow update` refuses a Git install, and
  `uv tool install gflow-cli` would replace the fork with the PyPI package.
- `--with playwright==...` keeps the version in `uv.lock`, which a tool install ignores.
- For an MCP client, install the fork and then run `gflow mcp setup` ([MCP.md](MCP.md)). `gflow apps`
  itself has no MCP tools; layers and SVG do, through `gflow_decompose_image_layers` and
  `gflow_generate_svg_layers`.

## Commands

Flow Tools are Google-authored mini-apps that run inside a Flow project at
`flow.google.com/project/<project>/tool/<tool>?mode=APP`. `gflow apps` drives four of the Nano
Banana 3 set, once per call, and saves the result locally.

| Command | Tool | Input | Output | Measured |
|---|---|---|---|---|
| `gflow apps cutout IMAGE [--object NAME] --out-file F.png` | Collage, Cut Out | image file, optional object name | transparent PNG of the object | ~40 s |
| `gflow apps sticker PROMPT [--style S] --out-file F.png` | Sticker Maker | prompt | transparent PNG with a die-cut border | ~35 s |
| `gflow apps extract IMAGE --out-dir DIR` | Image Extract | image file | one PNG per layer (alpha), a repainted background JPEG, `manifest.json` | ~80 s |
| `gflow apps svg PROMPT --out-file F.svg` | SVG Editor | prompt | SVG with live `<text>` and one `<image>` per picture layer | 70-110 s |
| `gflow apps list` | - | - | the registry, including the tools that are Flow-UI only | instant |

All commands take `--project` (default: the `GFLOW_CLI_PROJECT` pin, else a project titled
"gflow apps" is created), `--profile`, `--timeout`, `--browser-visibility` and `--json`.
Times were measured on 2026-12-10 and 2026-12-11, macOS, headless Chrome, a Google AI Pro account.

## Layers and SVG: two ways

Since v0.117.0 upstream splits images and makes SVGs over direct HTTP. Prefer those two; the
`apps` versions stay as a fallback. Measured on 2026-12-11 with the same image and prompt:

| Job | `gflow image ...` (preferred) | `gflow apps ...` |
|---|---|---|
| Split into layers | `image layers`: 103 s; every layer is a full-canvas PNG at the source size (2720x1530), so they stack at 0,0; `--prompt` guides the split | `apps extract`: 71 s; a 1200 px copy, layers cropped, offsets in `manifest.json` |
| Layered SVG | `image svg`: 66 s; a 1.5 KB SVG next to its 2720x1530 pictures, or `--embed`; also `--aspect`, `--image` (image to SVG) and `--ref` | `apps svg`: 82 s; one self-contained 32 MB file |

## What to know before using them

- **No credits.** Every run above left the account's credit balance unchanged, although Flow's
  own page says a tool may use credits. Tools draw on the per-model daily image quota instead.
- **The profile is busy for the whole run.** A tool run holds the profile lease for 30 to 110
  seconds. A second gflow process on the same profile fails at once with exit 11 unless
  `GFLOW_CLI_LEASE_WAIT_SECONDS` is set (for example `180`), which makes it wait its turn.
- **Results are also kept by Flow.** Each tool saves its session in the project, and uploads
  land in the project's library. Use a dedicated project if that matters.
- **Layer scale.** Image Extract works on a copy whose long edge is 1200 px. `manifest.json`
  gives that canvas size and each layer's top-left position on it, back to front (`z` 0 is the
  background), so the layers recompose with plain overlays.
- **SVG layers are rasters.** The SVG has real `<text>` elements (fonts are loaded from Google
  Fonts by `@import`), but picture layers are embedded PNGs, not vector paths. Files are large
  (15 to 32 MB).
- **Watermark.** Outputs carry Gemini's sparkle mark in a corner, transparent ones included.
- **Selectors are English.** The tool frame is English whatever the account's locale is; the
  recipes never click the localized host page by text. A label Google renames surfaces as
  `UiSelectorDriftError` (exit 23).
- **Stale sessions.** A tool restores its previous session when it opens. Every recipe records
  what is on screen first and waits for something new, so an earlier result is never returned
  as this run's.
- **First run in a project.** Sticker Maker opens on a welcome dialog until the project has a
  sticker. The recipe goes through the dialog's own button.

## Not automated

These work in the Flow UI and are listed by `gflow apps list`, but they are interactive by
design and have no command: Parallax Poster, Blueprint Editor, Image Brush, Form Fill. The same
goes for the in-project image editor (object detection, per-object recolour, background removal
and extraction with a change queue).

## Tests

`tests/cli/test_flow_apps.py` covers the registry, the manifest, the data-URL and SVG helpers,
the command surface and the welcome dialog. The rest of the Playwright recipes in
`flow_apps_driver.py` are measured live only; they have no offline test.
