# SPDX-License-Identifier: MIT
"""'gflow apps': drive Flow Tools, Google's mini-apps inside a Flow project.

Fork addition (AppleFE/gflow-cli). The Nano Banana 3 tools do what the generation
endpoints cannot: split an image into layers, cut an object out, make a sticker on a
transparent background, build a layered SVG. See docs/FLOW_TOOLS.md.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

import click
import structlog
from rich.console import Console
from rich.markup import escape
from rich.table import Table

from gflow_cli import json_output
from gflow_cli._cli_helpers import (
    _make_provider_dir,
    _resolve_profile,
    _validate_project_id,
    browser_visibility_option,
    default_project,
    ensure_project,
    output_format_option,
    print_result_warnings,
    run_with_handlers,
    spends_credits,
)
from gflow_cli.api.client import FlowApiClient
from gflow_cli.api.generation_route import plan_visibility
from gflow_cli.config import get_settings
from gflow_cli.flow_apps import FLOW_APPS, STICKER_STYLES, FlowApp, app_by_key

if TYPE_CHECKING:
    from playwright.async_api import Frame, Page

console = Console()
logger = structlog.get_logger(__name__)

#: Title of the project 'gflow apps' creates when none is given or pinned.
DEFAULT_PROJECT_TITLE = "gflow apps"


@click.group("apps")
def apps() -> None:
    """Drive Flow Tools (Nano Banana 3 mini-apps): layers, cutouts, stickers, SVG.

    Each command opens the tool inside a Flow project on flow.google.com, runs it once
    and saves the result locally. Tools bill no credits. Results are also kept in the
    project's library by Flow itself.
    """


def _project_option(f: Any) -> Any:
    return click.option(
        "--project",
        "project_id",
        default=None,
        callback=_validate_project_id,
        help=(
            "Flow project the tool runs in. Defaults to the GFLOW_CLI_PROJECT pin; "
            "with neither, a project titled 'gflow apps' is created."
        ),
    )(f)


def _profile_option(f: Any) -> Any:
    return click.option("--profile", default=None, help="Profile name (overrides default).")(f)


def _timeout_option(f: Any) -> Any:
    return click.option(
        "--timeout",
        "timeout_s",
        type=click.FloatRange(min=30, max=900),
        default=300.0,
        show_default=True,
        help="Seconds to wait for the tool to finish.",
    )(f)


def _existing_image(_ctx: click.Context, param: click.Parameter, value: Path) -> Path:
    if value.suffix.lower() not in {".png", ".jpg", ".jpeg", ".webp"}:
        msg = "image must be a .png, .jpg, .jpeg or .webp file."
        raise click.BadParameter(msg, param=param)
    return value


async def _run_app(
    *,
    profile_name: str,
    profile_dir: Path,
    project_id: str | None,
    app: FlowApp,
    recipe: Any,
    as_json: bool,
) -> None:
    from gflow_cli import flow_apps_driver

    settings = get_settings()
    # Measured headless on flow.google.com (macOS, 2026-12-10); 'headed' still wins.
    visibility = plan_visibility(settings.browser_visibility, ())
    resolved = default_project(project_id, None, profile_name)
    async with FlowApiClient(profile_dir=profile_dir, visibility=visibility) as client:
        project, warnings = await ensure_project(client, resolved, DEFAULT_PROJECT_TITLE)
        page = client.page
        frame = await flow_apps_driver.open_app(page, project, app)
        result: dict[str, Any] = await recipe(page, frame, app)
    payload = {"project_id": project, **result}
    if warnings:
        payload["warnings"] = warnings
    if as_json:
        json_output.emit(payload)
        return
    _print_result(payload)
    print_result_warnings(console, warnings)


def _print_result(payload: dict[str, Any]) -> None:
    if "layers" in payload:
        canvas = payload["canvas"]
        table = Table(title=f"Layers on a {canvas['width']}x{canvas['height']} canvas")
        for column in ("z", "name", "file", "x", "y", "size"):
            table.add_column(column)
        for layer in payload["layers"]:
            table.add_row(
                str(layer["z"]),
                escape(layer["name"]),
                escape(layer["file"]),
                str(layer["x"]),
                str(layer["y"]),
                f"{layer['width']}x{layer['height']}",
            )
        console.print(table)
        console.print(f"Saved: {escape(payload['out_dir'])} (manifest.json lists the layers)")
        return
    console.print(f"Saved: {escape(payload['file'])}")


def _launch(
    *,
    cli_command: str,
    profile: str | None,
    project_id: str | None,
    app_key: str,
    recipe: Any,
    as_json: bool,
) -> None:
    profile_name = _resolve_profile(profile)
    profile_dir = _make_provider_dir(profile_name)
    run_with_handlers(
        lambda: _run_app(
            profile_name=profile_name,
            profile_dir=profile_dir,
            project_id=project_id,
            app=app_by_key(app_key),
            recipe=recipe,
            as_json=as_json,
        ),
        cli_command=cli_command,
        as_json=as_json,
    )


@spends_credits(False)
@apps.command("list")
@output_format_option(allow_id=False)
def list_apps(as_json: bool = False) -> None:
    """List the Flow Tools gflow knows and which command drives each."""
    if as_json:
        json_output.emit(
            {
                "apps": [
                    {
                        "key": app.key,
                        "name": app.name,
                        "tool_id": app.tool_id,
                        "summary": app.summary,
                        "command": f"apps {app.command}" if app.command else None,
                    }
                    for app in FLOW_APPS
                ]
            }
        )
        return
    table = Table(title="Flow Tools (Nano Banana 3)")
    for column in ("key", "name", "command", "what it does"):
        table.add_column(column)
    for app in FLOW_APPS:
        command = f"gflow apps {app.command}" if app.command else "(Flow UI only)"
        table.add_row(app.key, app.name, command, app.summary)
    console.print(table)


@spends_credits(False)
@apps.command("extract")
@output_format_option(allow_id=False)
@click.argument(
    "image", type=click.Path(exists=True, dir_okay=False, path_type=Path), callback=_existing_image
)
@click.option(
    "--out-dir",
    type=click.Path(file_okay=False, path_type=Path),
    required=True,
    help="Directory for the layer files and manifest.json.",
)
@_project_option
@_profile_option
@_timeout_option
@browser_visibility_option()
def extract(  # noqa: PLR0913 - one option per parameter
    image: Path,
    out_dir: Path,
    project_id: str | None,
    profile: str | None,
    timeout_s: float,
    as_json: bool = False,
) -> None:
    """Split IMAGE into transparent layers and a repainted background (Image Extract).

    Writes one file per layer plus manifest.json, which gives the canvas size and each
    layer's top-left position on it, back to front. Flow works on a copy whose long
    edge is 1200 px, so layers come back at that scale.
    """
    from gflow_cli import flow_apps_driver

    async def recipe(page: Page, frame: Frame, app: FlowApp) -> dict[str, Any]:
        return await flow_apps_driver.extract_layers(
            page, frame, app, image, out_dir, timeout_s=timeout_s
        )

    _launch(
        cli_command="apps extract",
        profile=profile,
        project_id=project_id,
        app_key="image-extract",
        recipe=recipe,
        as_json=as_json,
    )


@spends_credits(False)
@apps.command("cutout")
@output_format_option(allow_id=False)
@click.argument(
    "image", type=click.Path(exists=True, dir_okay=False, path_type=Path), callback=_existing_image
)
@click.option(
    "--object",
    "object_name",
    default=None,
    help="What to cut out, e.g. 'coffee mug'. Omit for the main subject.",
)
@click.option(
    "--out-file",
    type=click.Path(dir_okay=False, path_type=Path),
    required=True,
    help="Where to save the transparent PNG.",
)
@_project_option
@_profile_option
@_timeout_option
@browser_visibility_option()
def cutout(  # noqa: PLR0913 - one option per parameter
    image: Path,
    object_name: str | None,
    out_file: Path,
    project_id: str | None,
    profile: str | None,
    timeout_s: float,
    as_json: bool = False,
) -> None:
    """Cut an object out of IMAGE as a transparent PNG (Collage's Cut Out)."""
    from gflow_cli import flow_apps_driver

    async def recipe(page: Page, frame: Frame, app: FlowApp) -> dict[str, Any]:
        return await flow_apps_driver.cut_out(
            page, frame, app, image, out_file, object_name=object_name, timeout_s=timeout_s
        )

    _launch(
        cli_command="apps cutout",
        profile=profile,
        project_id=project_id,
        app_key="collage",
        recipe=recipe,
        as_json=as_json,
    )


@spends_credits(False)
@apps.command("sticker")
@output_format_option(allow_id=False)
@click.argument("prompt")
@click.option(
    "--style",
    type=click.Choice(sorted(STICKER_STYLES)),
    default="none",
    show_default=True,
    help="Sticker Maker style preset.",
)
@click.option(
    "--out-file",
    type=click.Path(dir_okay=False, path_type=Path),
    required=True,
    help="Where to save the transparent PNG.",
)
@_project_option
@_profile_option
@_timeout_option
@browser_visibility_option()
def sticker(  # noqa: PLR0913 - one option per parameter
    prompt: str,
    style: str,
    out_file: Path,
    project_id: str | None,
    profile: str | None,
    timeout_s: float,
    as_json: bool = False,
) -> None:
    """Make a sticker on a transparent background from PROMPT (Sticker Maker)."""
    from gflow_cli import flow_apps_driver

    async def recipe(page: Page, frame: Frame, app: FlowApp) -> dict[str, Any]:
        return await flow_apps_driver.make_sticker(
            page, frame, app, prompt, out_file, style=style, timeout_s=timeout_s
        )

    _launch(
        cli_command="apps sticker",
        profile=profile,
        project_id=project_id,
        app_key="sticker-maker",
        recipe=recipe,
        as_json=as_json,
    )


@spends_credits(False)
@apps.command("svg")
@output_format_option(allow_id=False)
@click.argument("prompt")
@click.option(
    "--out-file",
    type=click.Path(dir_okay=False, path_type=Path),
    required=True,
    help="Where to save the .svg file.",
)
@_project_option
@_profile_option
@_timeout_option
@browser_visibility_option()
def svg(
    prompt: str,
    out_file: Path,
    project_id: str | None,
    profile: str | None,
    timeout_s: float,
    as_json: bool = False,
) -> None:
    """Create a layered SVG with live text from PROMPT (SVG Editor).

    The file holds real <text> elements and one <image> per picture layer; the picture
    layers are embedded rasters, not vector paths.
    """
    from gflow_cli import flow_apps_driver

    async def recipe(page: Page, frame: Frame, app: FlowApp) -> dict[str, Any]:
        return await flow_apps_driver.svg_from_prompt(
            page, frame, app, prompt, out_file, timeout_s=timeout_s
        )

    _launch(
        cli_command="apps svg",
        profile=profile,
        project_id=project_id,
        app_key="svg-editor",
        recipe=recipe,
        as_json=as_json,
    )
