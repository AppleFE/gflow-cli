# SPDX-License-Identifier: MIT
"""'gflow apps': the pure helpers and the command surface (no browser)."""

from __future__ import annotations

import asyncio
import base64
import json

import pytest
from click.testing import CliRunner

from gflow_cli import flow_apps_driver
from gflow_cli.cli import main
from gflow_cli.flow_apps import (
    FLOW_APPS,
    STICKER_STYLES,
    ExtractedLayer,
    app_by_key,
    build_manifest,
    decode_data_url,
    layer_filename,
    slugify,
    standalone_svg,
    tool_url,
)


def test_registry_keys_ids_and_commands_are_unique() -> None:
    assert len({app.key for app in FLOW_APPS}) == len(FLOW_APPS) == 8
    assert len({app.tool_id for app in FLOW_APPS}) == len(FLOW_APPS)
    commands = [app.command for app in FLOW_APPS if app.command]
    assert sorted(commands) == ["cutout", "extract", "sticker", "svg"]


def test_app_by_key_names_the_known_keys_on_a_miss() -> None:
    assert app_by_key("image-extract").name == "Image Extract"
    with pytest.raises(KeyError, match="image-extract"):
        app_by_key("nope")


def test_tool_url_is_the_app_mode_page_of_the_project() -> None:
    assert tool_url("proj-1", "tool-9") == (
        "https://flow.google.com/project/proj-1/tool/tool-9?mode=APP"
    )


@pytest.mark.parametrize(
    ("mime", "extension"),
    [("image/png", "png"), ("image/jpeg", "jpg"), ("image/svg+xml", "svg"), ("image/webp", "webp")],
)
def test_decode_data_url_returns_bytes_and_extension(mime: str, extension: str) -> None:
    payload = base64.b64encode(b"\x89PNG-bytes").decode()
    assert decode_data_url(f"data:{mime};base64,{payload}") == (b"\x89PNG-bytes", extension)


def test_decode_data_url_reads_percent_encoded_text() -> None:
    assert decode_data_url("data:image/svg+xml,%3Csvg%2F%3E") == (b"<svg/>", "svg")


@pytest.mark.parametrize("bad", ["https://example.com/a.png", "data:image/png;base64,@@@"])
def test_decode_data_url_refuses_what_it_cannot_decode(bad: str) -> None:
    with pytest.raises(ValueError, match="data: URL"):
        decode_data_url(bad)


def test_slugify_and_layer_filename() -> None:
    assert slugify("Layer 4") == "layer-4"
    assert slugify("!!!") == "layer"
    assert layer_filename(0, "Background", "jpg") == "layer-00-background.jpg"
    assert layer_filename(3, "Layer 3", "png") == "layer-03-layer-3.png"


def test_build_manifest_orders_layers_back_to_front() -> None:
    front = ExtractedLayer("Layer 1", 1, 62, 140, 1108, 524, "layer-01-layer-1.png")
    back = ExtractedLayer("Background", 0, 0, 0, 1200, 675, "layer-00-background.jpg")
    manifest = build_manifest(source="shot.png", canvas=(1200, 675), layers=[front, back])
    assert manifest["canvas"] == {"width": 1200, "height": 675}
    assert [layer["name"] for layer in manifest["layers"]] == ["Background", "Layer 1"]
    assert manifest["layers"][1] == {
        "name": "Layer 1",
        "file": "layer-01-layer-1.png",
        "z": 1,
        "x": 62,
        "y": 140,
        "width": 1108,
        "height": 524,
    }


def test_standalone_svg_declares_the_namespaces_it_needs() -> None:
    out = standalone_svg('<svg viewBox="0 0 1 1"><image xlink:href="a.png"/></svg>')
    assert out.startswith('<?xml version="1.0" encoding="UTF-8"?>\n<svg viewBox="0 0 1 1" xmlns=')
    assert 'xmlns:xlink="http://www.w3.org/1999/xlink"' in out
    already = '<svg xmlns="http://www.w3.org/2000/svg"><text>hi</text></svg>'
    assert standalone_svg(already).count("xmlns=") == 1
    with pytest.raises(ValueError, match="no <svg> root"):
        standalone_svg("<div/>")


def test_apps_list_json_names_every_tool_and_its_command() -> None:
    result = CliRunner().invoke(main, ["apps", "list", "--json"])
    assert result.exit_code == 0, result.output
    listed = {app["key"]: app["command"] for app in json.loads(result.output)["apps"]}
    assert listed["image-extract"] == "apps extract"
    assert listed["image-brush"] is None
    assert len(listed) == 8


def test_apps_help_lists_the_commands() -> None:
    result = CliRunner().invoke(main, ["apps", "--help"])
    assert result.exit_code == 0
    for name in ("cutout", "extract", "list", "sticker", "svg"):
        assert name in result.output


def test_extract_refuses_a_non_image_before_any_browser(tmp_path) -> None:  # noqa: ANN001
    note = tmp_path / "note.txt"
    note.write_text("x")
    result = CliRunner().invoke(main, ["apps", "extract", str(note), "--out-dir", str(tmp_path)])
    assert result.exit_code == 2
    assert "image must be" in result.output


def test_sticker_style_choices_match_the_registry() -> None:
    result = CliRunner().invoke(
        main, ["apps", "sticker", "a cat", "--style", "neon", "--out-file", "x.png"]
    )
    assert result.exit_code == 2
    assert set(STICKER_STYLES) >= {"none", "die-cut", "emblem"}


class _Button:
    def __init__(self, name: str, visible: bool, clicked: list[str]) -> None:
        self._name, self._visible, self._clicked = name, visible, clicked
        self.first = self

    async def is_visible(self) -> bool:
        return self._visible

    async def click(self, *, timeout: float) -> None:
        self._clicked.append(self._name)


class _StickerPanel:
    def __init__(self, *, welcome: bool) -> None:
        self._welcome = welcome
        self.clicked: list[str] = []

    def get_by_role(self, _role: str, *, name: str, exact: bool = False) -> _Button:
        return _Button(name, name != "Write a Prompt" or self._welcome, self.clicked)


@pytest.mark.parametrize(("welcome", "clicked"), [(True, "Write a Prompt"), (False, "Prompt")])
def test_sticker_prompt_is_reached_through_the_welcome_dialog_when_it_is_up(
    welcome: bool, clicked: str
) -> None:
    # A project with no sticker yet opens on a dialog that takes the panel's clicks.
    panel = _StickerPanel(welcome=welcome)
    asyncio.run(flow_apps_driver._choose_prompt_source(panel))  # pyright: ignore[reportArgumentType, reportPrivateUsage]
    assert panel.clicked == [clicked]
