# SPDX-License-Identifier: MIT
"""Flow Tools ("apps") behind 'gflow apps': the registry and the pure helpers.

Flow Tools are Google-authored mini-apps that run in a sandboxed frame inside a Flow
project (flow.google.com/project/<id>/tool/<toolId>). The Nano Banana 3 set adds layer
extraction, layered SVGs, stickers and cutouts, none of which the generation endpoints
expose. Tool ids are the same in every project (measured 2026-12-10 on two projects).

Everything here is pure, so it is unit-tested; the Playwright recipes live in
flow_apps_driver.py and are measured live only.
"""

from __future__ import annotations

import base64
import binascii
import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import unquote_to_bytes

#: The only host that serves Flow Tools. Accounts Flow still serves on labs.google have
#: no measured tool surface.
FLOW_TOOLS_HOST = "flow.google.com"


@dataclass(frozen=True, slots=True)
class FlowApp:
    """One Flow Tool: its registry key, the label Flow shows, and its tool id."""

    key: str
    name: str
    tool_id: str
    summary: str
    #: The 'gflow apps' subcommand that drives it, or None when it is interactive only.
    command: str | None = None


FLOW_APPS: tuple[FlowApp, ...] = (
    FlowApp(
        "image-extract",
        "Image Extract",
        "22828335-3c58-4258-8504-424a6f3ece94",
        "Split an image into transparent layers over a repainted background",
        "extract",
    ),
    FlowApp(
        "svg-editor",
        "SVG Editor",
        "442b033c-e78d-41be-a70c-36fc4d4b1c0b",
        "Layered SVG with live text, from a prompt or from an image",
        "svg",
    ),
    FlowApp(
        "sticker-maker",
        "Sticker Maker",
        "fa6b4436-72fa-4d27-a3e7-4464ac1ad3a2",
        "Sticker on a transparent background, from a prompt or a photo",
        "sticker",
    ),
    FlowApp(
        "collage",
        "Collage",
        "630817e4-1aa2-4f86-9efd-f7f52600ea9f",
        "Cut a named object out of a photo as a transparent PNG; compose collages",
        "cutout",
    ),
    FlowApp(
        "parallax-poster",
        "Parallax Poster",
        "f1fb213c-59f8-4fea-8bdf-0045ba7076f4",
        "Split a poster into layers and animate them in 2.5D",
    ),
    FlowApp(
        "blueprint-editor",
        "Blueprint Editor",
        "f9be537f-f7fa-4c93-b106-729bc4e847ba",
        "Turn a room photo into an editable floor plan and re-render the room",
    ),
    FlowApp(
        "image-brush",
        "Image Brush",
        "fd5c468a-ffe4-4d00-a1b8-c16643d5ca37",
        "Paint with generated or imported objects as brushes",
    ),
    FlowApp(
        "form-fill",
        "Form Fill",
        "707fc1ee-83ee-417f-a551-9b8f392d0ade",
        "Fill a shape with text or an image in a chosen material",
    ),
)

#: Sticker Maker style buttons, by the value '--style' takes.
STICKER_STYLES: dict[str, str] = {
    "none": "No style",
    "die-cut": "Die-cut vinyl",
    "risograph": "Risograph",
    "patch": "Woven patch",
    "clay": "Polymer clay",
    "emblem": "Emblem",
}


def app_by_key(key: str) -> FlowApp:
    """The registered tool for *key*; KeyError names the known keys."""
    for app in FLOW_APPS:
        if app.key == key:
            return app
    known = ", ".join(a.key for a in FLOW_APPS)
    msg = f"unknown Flow Tool {key!r}; known: {known}"
    raise KeyError(msg)


def tool_url(project_id: str, tool_id: str) -> str:
    """The page that runs *tool_id* inside *project_id*."""
    return f"https://{FLOW_TOOLS_HOST}/project/{project_id}/tool/{tool_id}?mode=APP"


_DATA_URL = re.compile(r"^data:(?P<mime>[^;,]*)(?P<params>(?:;[^;,]*)*),(?P<data>.*)$", re.DOTALL)
_EXTENSIONS = {"jpeg": "jpg", "svg+xml": "svg"}


def decode_data_url(url: str) -> tuple[bytes, str]:
    """The bytes of a data: URL and the file extension its media type implies."""
    match = _DATA_URL.match(url)
    if match is None:
        msg = "not a data: URL"
        raise ValueError(msg)
    params = match.group("params").lower().split(";")
    data = match.group("data")
    if "base64" in params:
        try:
            raw = base64.b64decode(data, validate=True)
        except (binascii.Error, ValueError) as exc:
            msg = "data: URL holds invalid base64"
            raise ValueError(msg) from exc
    else:
        raw = unquote_to_bytes(data)
    subtype = match.group("mime").lower().partition("/")[2] or "bin"
    return raw, _EXTENSIONS.get(subtype, subtype)


def slugify(text: str, fallback: str = "layer") -> str:
    """A lowercase file-name-safe form of *text*."""
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return slug or fallback


@dataclass(frozen=True, slots=True)
class ExtractedLayer:
    """One layer of an Image Extract result, placed on the canvas by its top-left corner."""

    name: str
    z: int
    x: int
    y: int
    width: int
    height: int
    file: str


def layer_filename(z: int, name: str, extension: str) -> str:
    """The file name of the layer at stacking position *z* (0 is the back)."""
    return f"layer-{z:02d}-{slugify(name)}.{extension}"


def build_manifest(
    *, source: str, canvas: tuple[int, int], layers: list[ExtractedLayer]
) -> dict[str, Any]:
    """The manifest written next to extracted layers: canvas size and layers back to front."""
    ordered = sorted(layers, key=lambda layer: layer.z)
    return {
        "tool": "image-extract",
        "source": source,
        "canvas": {"width": canvas[0], "height": canvas[1]},
        "layers": [
            {
                "name": layer.name,
                "file": layer.file,
                "z": layer.z,
                "x": layer.x,
                "y": layer.y,
                "width": layer.width,
                "height": layer.height,
            }
            for layer in ordered
        ],
    }


_SVG_ROOT = re.compile(r"<svg\b[^>]*>", re.IGNORECASE)


def standalone_svg(markup: str) -> str:
    """Inline <svg> markup as a file that opens on its own (namespaces declared)."""
    root = _SVG_ROOT.search(markup)
    if root is None:
        msg = "markup has no <svg> root"
        raise ValueError(msg)
    tag = root.group(0)
    additions = ""
    if "xmlns=" not in tag:
        additions += ' xmlns="http://www.w3.org/2000/svg"'
    if "xmlns:xlink" not in tag and "xlink:" in markup:
        additions += ' xmlns:xlink="http://www.w3.org/1999/xlink"'
    body = markup[root.start() :]
    if additions:
        body = tag[:-1] + additions + ">" + body[len(tag) :]
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + body + "\n"
