# SPDX-License-Identifier: MIT
"""Playwright recipes for the Flow Tools that 'gflow apps' drives.

Every tool renders inside a sandboxed frame titled "Flow app". Its labels are English
whatever the account's locale is, so the recipes select by those labels inside the frame
and never click the localized host page by text. Each recipe was measured on
flow.google.com on 2026-12-10; a label that moved raises UiSelectorDriftError.

Tools restore their previous session, so no recipe may take "a result is on screen" as
its finish line: each one records what is there first and waits for something new.
"""

from __future__ import annotations

import asyncio
import json
import re
import shutil
import tempfile
import time
import uuid
from pathlib import Path
from typing import TYPE_CHECKING, Any

import structlog

from gflow_cli.errors import FlowAppError, UiSelectorDriftError
from gflow_cli.flow_apps import (
    STICKER_STYLES,
    ExtractedLayer,
    FlowApp,
    build_manifest,
    decode_data_url,
    layer_filename,
    standalone_svg,
    tool_url,
)

if TYPE_CHECKING:
    from playwright.async_api import Frame, Page

logger = structlog.get_logger(__name__)

APP_FRAME_TITLE = "Flow app"
_POLL_S = 1.0

_LAYERS_JS = """() => {
  const seen = new Set(); const out = [];
  for (const im of document.querySelectorAll('img[alt]')) {
    const name = im.alt;
    if (!/^(Layer \\d+|Background)$/.test(name) || seen.has(name)) continue;
    seen.add(name);
    const src = im.currentSrc || im.src;
    out.push({name, width: im.naturalWidth, height: im.naturalHeight, src});
  }
  return out;
}"""
_SOURCE_SIZE_JS = """() => {
  const im = document.querySelector('img[alt="Uploaded image being layered"]');
  return im ? [im.naturalWidth, im.naturalHeight] : null;
}"""
_POSITION_JS = """() => [...document.querySelectorAll('input[type=number]')]
  .slice(0, 2).map(i => i.value)"""
_PNG_IMAGES_JS = """() => [...document.querySelectorAll('img')]
  .map(im => ({
    src: im.currentSrc || im.src, width: im.naturalWidth, height: im.naturalHeight,
    alt: im.alt || '',
  }))
  .filter(im => im.src.startsWith('data:image/png'))"""
_SVG_SCENES_JS = """() => [...document.querySelectorAll('svg')]
  .filter(s => s.clientWidth > 200).map(s => s.outerHTML)"""
_BODY_TEXT_JS = "() => document.body.innerText"
_STICKER_READY = ", ready"
_STICKERS_JS = """() => [...document.querySelectorAll('button[aria-pressed][aria-label]')]
  .map(b => b.getAttribute('aria-label'))
  .filter(label => /, [a-z]+$/.test(label))"""


def _drift(app: FlowApp, what: str) -> UiSelectorDriftError:
    return UiSelectorDriftError(detail=f"Flow Tool '{app.name}': {what}", charged="no")


def _signature(items: list[dict[str, Any]]) -> str:
    return "|".join(f"{i.get('name', '')}:{len(i['src'])}:{i['src'][-24:]}" for i in items)


async def _find_app_frame(page: Page) -> Frame | None:
    for frame in page.frames:
        try:
            if await frame.title() == APP_FRAME_TITLE:
                return frame
        except Exception:  # noqa: BLE001, S112 - a frame can detach while it is being read
            continue
    return None


async def open_app(page: Page, project_id: str, app: FlowApp, *, timeout_s: float = 45.0) -> Frame:
    """Open *app* in *project_id* and return the frame the tool runs in."""
    url = tool_url(project_id, app.tool_id)
    await page.goto(url, wait_until="domcontentloaded", timeout=60_000)
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if "/tool/" not in page.url:
            raise FlowAppError(
                detail=f"Flow redirected the tool page to {page.url.split('?')[0]}",
                charged="no",
            )
        frame = await _find_app_frame(page)
        if frame is not None:
            # The tool restores its last session a moment after the frame appears.
            await asyncio.sleep(4.0)
            logger.info("flow_app.opened", app=app.key, project_id=project_id)
            return frame
        await asyncio.sleep(0.5)
    raise _drift(app, f"the tool frame never appeared at {url}")


async def _wait_busy_cycle(
    frame: Frame, app: FlowApp, text: str, *, appear_s: float, finish_s: float
) -> None:
    """Wait for the progress message *text* to show and then to go away."""
    progress = frame.get_by_text(text, exact=False).first
    try:
        await progress.wait_for(state="visible", timeout=appear_s * 1000)
    except Exception as exc:
        raise _drift(app, f"the progress message {text!r} never appeared") from exc
    try:
        await progress.wait_for(state="hidden", timeout=finish_s * 1000)
    except Exception as exc:
        raise FlowAppError(
            detail=f"Flow Tool '{app.name}' was still working after {finish_s:.0f} s",
            charged="no",
        ) from exc


async def _wait_until(
    probe: Any, app: FlowApp, what: str, *, timeout_s: float, error: type = UiSelectorDriftError
) -> Any:
    """Poll the async *probe* until it returns something truthy."""
    deadline = time.monotonic() + timeout_s
    while True:
        value = await probe()
        if value:
            return value
        if time.monotonic() >= deadline:
            raise error(detail=f"Flow Tool '{app.name}': {what}", charged="no")
        await asyncio.sleep(_POLL_S)


async def extract_layers(
    page: Page, frame: Frame, app: FlowApp, image: Path, out_dir: Path, *, timeout_s: float
) -> dict[str, Any]:
    """Run Image Extract on *image*: write each layer and manifest.json into *out_dir*."""
    before = _signature(await frame.evaluate(_LAYERS_JS))
    upload = frame.locator("input[type=file]").first
    try:
        await upload.set_input_files(str(image), timeout=15_000)
    except Exception as exc:
        raise _drift(app, "no file input to upload the image to") from exc
    await _wait_busy_cycle(frame, app, "Extracting layers", appear_s=30, finish_s=timeout_s)

    async def fresh_layers() -> list[dict[str, Any]] | None:
        found = await frame.evaluate(_LAYERS_JS)
        return found if found and _signature(found) != before else None

    # The new layers replace the restored ones a moment after the dialog closes.
    found = await _wait_until(
        fresh_layers, app, "no new layers appeared after extraction", timeout_s=30
    )
    await asyncio.sleep(1.5)
    found = await frame.evaluate(_LAYERS_JS)
    background = next((layer for layer in found if layer["name"] == "Background"), found[-1])
    canvas = (int(background["width"]), int(background["height"]))
    _check_same_shape(app, await frame.evaluate(_SOURCE_SIZE_JS), canvas)

    out_dir.mkdir(parents=True, exist_ok=True)
    layers: list[ExtractedLayer] = []
    # The panel lists layers front to back; z counts from the back.
    for index, item in enumerate(found):
        z = len(found) - 1 - index
        x, y = await _layer_position(frame, app, item["name"])
        data, extension = decode_data_url(item["src"])
        name = layer_filename(z, item["name"], extension)
        (out_dir / name).write_bytes(data)
        layers.append(
            ExtractedLayer(item["name"], z, x, y, int(item["width"]), int(item["height"]), name)
        )
    manifest = build_manifest(source=image.name, canvas=canvas, layers=layers)
    manifest_path = out_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    logger.info("flow_app.extract_done", layers=len(layers), out_dir=str(out_dir))
    return {**manifest, "out_dir": str(out_dir), "manifest": str(manifest_path)}


def _check_same_shape(app: FlowApp, source: list[int] | None, canvas: tuple[int, int]) -> None:
    """Refuse layers whose canvas is not the shape of the image just uploaded."""
    if not source or not source[0] or not source[1] or not canvas[0] or not canvas[1]:
        return
    if abs(source[0] / source[1] - canvas[0] / canvas[1]) > 0.03:
        raise _drift(
            app,
            f"the layers on screen ({canvas[0]}x{canvas[1]}) are not from the uploaded "
            f"image ({source[0]}x{source[1]})",
        )


async def _layer_position(frame: Frame, app: FlowApp, name: str) -> tuple[int, int]:
    try:
        await frame.get_by_text(name, exact=True).first.click(timeout=5_000)
    except Exception as exc:
        raise _drift(app, f"could not select the layer {name!r}") from exc
    await asyncio.sleep(0.6)
    values = await frame.evaluate(_POSITION_JS)
    try:
        return round(float(values[0])), round(float(values[1]))
    except (IndexError, TypeError, ValueError) as exc:
        raise _drift(app, f"could not read the position of the layer {name!r}") from exc


async def _choose_prompt_source(frame: Frame) -> None:
    """Switch Sticker Maker to making stickers from a prompt.

    In a project with no sticker yet, a welcome dialog covers the panel and takes every
    click meant for it, so the dialog's own prompt button is the only way in.
    """
    welcome = frame.get_by_role("button", name="Write a Prompt").first
    if await welcome.is_visible():
        await welcome.click(timeout=8_000)
        return
    await frame.get_by_role("button", name="Prompt", exact=True).first.click(timeout=8_000)


async def make_sticker(  # noqa: PLR0913 - one recipe, its inputs
    page: Page,
    frame: Frame,
    app: FlowApp,
    prompt: str,
    out_file: Path,
    *,
    style: str,
    timeout_s: float,
) -> dict[str, Any]:
    """Generate a sticker from *prompt* and save its transparent PNG to *out_file*."""
    before: list[str] = await frame.evaluate(_STICKERS_JS)
    try:
        await _choose_prompt_source(frame)
        await frame.get_by_placeholder("Describe your sticker", exact=False).first.fill(prompt)
        await frame.get_by_role("button", name=STICKER_STYLES[style]).first.click(timeout=5_000)
        await frame.get_by_role("button", name="Generate", exact=True).first.click(timeout=5_000)
    except Exception as exc:
        raise _drift(app, "the prompt, style or Generate control is missing") from exc

    async def new_sticker() -> str | None:
        # The tray keeps earlier stickers and Export stays enabled on them, so the
        # finish line is one more tray entry whose label says it is ready.
        now: list[str] = await frame.evaluate(_STICKERS_JS)
        if len(now) <= len(before):
            return None
        remaining = list(before)
        for label in now:
            if label in remaining:
                remaining.remove(label)
            elif label.endswith(_STICKER_READY):
                return label
        return None

    label = await _wait_until(
        new_sticker,
        app,
        "the sticker was not ready in time",
        timeout_s=timeout_s,
        error=FlowAppError,
    )
    await asyncio.sleep(1.0)
    choose = "Select " + label.removesuffix(_STICKER_READY)
    try:
        await frame.get_by_role("button", name="Export").first.click(timeout=5_000)
        dialog = frame.get_by_role("dialog")
        # The dialog remembers its last format; Sheet would save a print sheet.
        await dialog.get_by_role("tab", name="Image").first.click(timeout=5_000)
        await dialog.get_by_role("button", name=choose, exact=True).first.click(timeout=5_000)
        async with page.expect_download(timeout=60_000) as download_info:
            await dialog.get_by_role("button", name="Download").first.click(timeout=8_000)
        download = await download_info.value
    except Exception as exc:
        raise _drift(app, "the export dialog did not hand over a download") from exc
    out_file.parent.mkdir(parents=True, exist_ok=True)
    await download.save_as(str(out_file))
    logger.info("flow_app.sticker_done", out_file=str(out_file))
    return {"tool": app.key, "prompt": prompt, "style": style, "file": str(out_file)}


async def cut_out(  # noqa: PLR0913 - one recipe, its inputs
    page: Page,
    frame: Frame,
    app: FlowApp,
    image: Path,
    out_file: Path,
    *,
    object_name: str | None,
    timeout_s: float,
) -> dict[str, Any]:
    """Cut *object_name* (or the main subject) out of *image* as a transparent PNG."""
    before = {item["src"] for item in await frame.evaluate(_PNG_IMAGES_JS)}
    with tempfile.TemporaryDirectory(prefix="gflow-cutout-") as tmp:
        # The tile's alt text is the file name, which is how the upload is found again.
        staged = Path(tmp) / f"gflow-{uuid.uuid4().hex[:10]}{image.suffix.lower() or '.png'}"
        shutil.copyfile(image, staged)
        try:
            await frame.locator("input[type=file]").first.set_input_files(
                str(staged), timeout=15_000
            )
            photo = frame.locator(f'img[alt="{staged.name}"]').first
            await photo.wait_for(state="attached", timeout=45_000)
        except Exception as exc:
            raise _drift(app, "the photo did not appear under Your Photos") from exc
    try:
        tile = (
            frame.locator("div")
            .filter(has=frame.locator(f'img[alt="{staged.name}"]'))
            .filter(has_text="Cut Out")
            .last
        )
        await tile.get_by_text("Cut Out", exact=True).first.click(timeout=8_000)
        if object_name:
            await frame.get_by_placeholder("Optional: name the object", exact=False).first.fill(
                object_name
            )
        await frame.get_by_role("button", name="Cut Out", exact=True).last.click(timeout=8_000)
    except Exception as exc:
        raise _drift(app, "the Cut Out dialog could not be driven") from exc

    async def new_cutout() -> dict[str, Any] | None:
        if "Cutting" in await frame.evaluate(_BODY_TEXT_JS):
            return None
        fresh = [i for i in await frame.evaluate(_PNG_IMAGES_JS) if i["src"] not in before]
        return max(fresh, key=lambda i: i["width"] * i["height"]) if fresh else None

    await asyncio.sleep(2.0)
    found = await _wait_until(
        new_cutout, app, "no cutout appeared in time", timeout_s=timeout_s, error=FlowAppError
    )
    data, _extension = decode_data_url(found["src"])
    out_file.parent.mkdir(parents=True, exist_ok=True)
    out_file.write_bytes(data)
    logger.info("flow_app.cutout_done", out_file=str(out_file))
    return {
        "tool": app.key,
        "source": image.name,
        "object": object_name,
        "file": str(out_file),
        "width": int(found["width"]),
        "height": int(found["height"]),
    }


async def svg_from_prompt(
    page: Page, frame: Frame, app: FlowApp, prompt: str, out_file: Path, *, timeout_s: float
) -> dict[str, Any]:
    """Create a layered SVG from *prompt* and save it to *out_file*."""
    before = set(await frame.evaluate(_SVG_SCENES_JS))
    try:
        box = frame.get_by_placeholder("Create a new image with editable layers", exact=False)
        await box.first.fill(prompt, timeout=8_000)
        await frame.get_by_role("button", name="Create", exact=True).first.click(timeout=5_000)
    except Exception as exc:
        raise _drift(app, "the prompt box or the Create button is missing") from exc
    await _wait_busy_cycle(frame, app, "Creating editable layers", appear_s=30, finish_s=timeout_s)

    async def new_scene() -> str | None:
        fresh = [markup for markup in await frame.evaluate(_SVG_SCENES_JS) if markup not in before]
        return max(fresh, key=len) if fresh else None

    markup = await _wait_until(new_scene, app, "no new SVG scene appeared", timeout_s=30)
    out_file.parent.mkdir(parents=True, exist_ok=True)
    out_file.write_text(standalone_svg(markup), encoding="utf-8")
    counts = {
        "text": len(re.findall(r"<text\b", markup)),
        "image": len(re.findall(r"<image\b", markup)),
        "path": len(re.findall(r"<path\b", markup)),
    }
    logger.info("flow_app.svg_done", out_file=str(out_file), **counts)
    return {"tool": app.key, "prompt": prompt, "file": str(out_file), "elements": counts}
