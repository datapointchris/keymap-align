"""Command-line interface for keymap-align."""

import importlib.metadata
import os
import sys
from pathlib import Path
from typing import Annotated

import typer
from pyselfupdate import Config
from pyselfupdate import notify
from pyselfupdate.typercmd import run_update

from keymap_align.align import align_keymap_with_layout
from keymap_align.align import rerun_with_bundled_layout
from keymap_align.config import file_error_in_words
from keymap_align.config import find_config_file
from keymap_align.config import get_align_config
from keymap_align.config import load_config
from keymap_align.layout_resolver import LAYOUT_FILE_SAMPLE
from keymap_align.layout_resolver import LAYOUT_FILE_SUFFIX
from keymap_align.layout_resolver import PATH_SEPARATORS
from keymap_align.layout_resolver import describe_bundled_layout
from keymap_align.layout_resolver import get_bundled_layout_names
from keymap_align.layout_resolver import resolve_layout

ROOT_HELP = (
    "Align a ZMK keymap so its bindings sit in columns matching the keyboard's physical shape. "
    '`format` is the command to run, by hand or from an editor formatter. It rewrites the keymap '
    'in place, taking the layout from a flag or from a keymap_align.toml beside the keymap. '
    '`layouts list` names the boards that ship with the tool, which is what `format --layout` accepts.'
    '\n\n'
    'Run any partial command with no arguments or --help to see what comes next.'
)

ROOT_EPILOG = """
Examples:

[b]keymap-align format -k corne.keymap --layout corne42[/b] — align a keymap for a board that ships with the tool

[b]keymap-align layouts list[/b] — the boards --layout accepts
"""

FORMAT_HELP = (
    "Align a ZMK keymap so its bindings sit in columns matching the keyboard's physical shape. "
    'The layout is what tells the aligner where the physical gaps are, so every run needs one: '
    'name a bundled board with --layout, point at your own with --layout-file, or let a '
    'keymap_align.toml beside the keymap supply it. Pass one of the two flags at most. '
    'Either one beats the config file. '
    'Without --output the keymap is rewritten in place.'
    '\n\n'
    f'A layout file is a JSON object whose "layout" field holds one list per row: {LAYOUT_FILE_SAMPLE}. '
    'Each "X" is a key and each "-" is a gap. Every row has the same number of cells.'
    '\n\n'
    'Exits 0 when the keymap is aligned, 1 when the keymap, layout or config cannot be used, '
    'and 2 when the command is mistyped: both layout flags, no layout at all, a board name '
    'that does not ship with the tool, or a board name given to --layout-file.'
)

FORMAT_EPILOG = """
Examples:

[b]keymap-align format -k corne.keymap --layout corne42[/b] — a board that ships with the tool

[b]keymap-align format -k corne.keymap[/b] — layout named by keymap_align.toml beside the keymap

[b]keymap-align format -k corne.keymap -l split34.json[/b] — a layout this repo owns

[b]keymap-align format -k corne.keymap -o aligned.keymap[/b] — write elsewhere, leave the original
"""

LAYOUTS_EPILOG = """
Examples:

[b]keymap-align layouts list[/b] — the boards --layout accepts
"""

LAYOUTS_LIST_EPILOG = """
Examples:

[b]keymap-align layouts list[/b] — every name --layout accepts, with its key count and description

[b]keymap-align layouts list | cut -f1 | grep -x corne42[/b] — whether a board ships with the tool, exit 0 if it does
"""

UPDATE_EPILOG = """
Examples:

[b]keymap-align update --check[/b] — whether a newer release exists, without installing it

[b]keymap-align update[/b] — install the latest release
"""

# One config for `update` and the notice, so the notice never names a release `update` would not install.
UPDATE_CONFIG = Config(tool='keymap-align', owner='datapointchris')

app = typer.Typer(
    name='keymap-align',
    no_args_is_help=True,
    help=ROOT_HELP,
    epilog=ROOT_EPILOG,
    add_completion=False,
    context_settings={'help_option_names': ['-h', '--help']},
)
layouts_app = typer.Typer(
    name='layouts',
    no_args_is_help=True,
    help='The keyboard layouts that ship with the tool, each one a name `format --layout` accepts.',
    epilog=LAYOUTS_EPILOG,
)
app.add_typer(layouts_app, name='layouts')


def show_version(asked: bool) -> None:
    if not asked:
        return
    try:
        version = importlib.metadata.version('keymap-align')
    except importlib.metadata.PackageNotFoundError:
        version = 'unknown'
    print(f'keymap-align {version}')
    raise typer.Exit()


@app.callback()
def root(
    ctx: typer.Context,
    version: Annotated[
        bool | None,
        typer.Option('--version', callback=show_version, is_eager=True, help='Show the installed version and exit.'),
    ] = None,
) -> None:
    # `update` is already installing the release the notice would name.
    if ctx.invoked_subcommand != 'update':
        notify(UPDATE_CONFIG)


@app.command('format', help=FORMAT_HELP, short_help="Align a keymap's bindings into the columns of a layout.", epilog=FORMAT_EPILOG)
def format_keymap(
    keymap: Annotated[
        str,
        typer.Option('--keymap', '-k', metavar='KEYMAP', help='The .keymap file to align.', rich_help_panel='Input'),
    ],
    layout: Annotated[
        str | None,
        typer.Option(
            '--layout',
            metavar='BOARD|PATH',
            help=(
                'Bundled layout name, e.g. corne42, or a path to a layout JSON '
                f'(any value with {" or ".join(PATH_SEPARATORS)} or ending in {LAYOUT_FILE_SUFFIX}).'
            ),
            rich_help_panel='Layout',
        ),
    ] = None,
    layout_file: Annotated[
        str | None,
        typer.Option(
            '--layout-file',
            '-l',
            metavar='LAYOUT.json',
            help='Layout JSON to use instead of a bundled one: a "layout" grid of "X" keys and "-" gaps, as shown above.',
            rich_help_panel='Layout',
        ),
    ] = None,
    output: Annotated[
        str | None,
        typer.Option(
            '--output', '-o', metavar='PATH', help='Write here instead of rewriting the keymap in place.', rich_help_panel='Output'
        ),
    ] = None,
    debug: Annotated[
        bool,
        typer.Option(
            '--debug',
            help="Print the layout and each layer's grid, run every check, and write nothing.",
            rich_help_panel='Output',
        ),
    ] = False,
) -> None:
    if layout is not None and layout_file is not None:
        print('keymap-align: pass --layout or --layout-file, not both.', file=sys.stderr)
        raise typer.Exit(2)

    keymap_path = Path(keymap).resolve()
    config = {}
    config_path = find_config_file(keymap_path.parent)
    if config_path:
        try:
            config = load_config(config_path)
        except Exception as e:
            # With no layout flag, the unreadable file was the only place a layout could come from.
            if layout is None and layout_file is None:
                print(
                    f'keymap-align: no layout, because {config_path} cannot be used: {file_error_in_words(e)}. '
                    'Fix it so it parses, as in layout = "corne42", or pass --layout <name> for one of the '
                    f'bundled boards: {", ".join(get_bundled_layout_names())}.',
                    file=sys.stderr,
                )
                raise typer.Exit(1) from e
            print(f'keymap-align: warning: ignoring {config_path}: {file_error_in_words(e)}', file=sys.stderr)

    try:
        align_config = get_align_config(config, config_path)
    except ValueError as e:
        print(f'keymap-align: {config_path}: {e}', file=sys.stderr)
        raise typer.Exit(1) from e

    # os.path answers False for a path it may not reach, where Path.exists raises.
    if layout_file is not None and not os.path.exists(layout_file):
        bundled_name = layout_file.removesuffix('.json')
        if bundled_name in get_bundled_layout_names():
            print(
                f"keymap-align: layout file '{layout_file}' not found. --layout-file (-l) reads a file, "
                f'and {bundled_name} is a bundled layout, which --layout names:',
                file=sys.stderr,
            )
            print(f'  {rerun_with_bundled_layout(keymap, bundled_name, output, debug)}', file=sys.stderr)
            raise typer.Exit(2)

    try:
        layout_context = resolve_layout(layout, layout_file, align_config.layout)
    except ValueError as e:
        print(f'keymap-align: {e}', file=sys.stderr)
        # An unknown board in keymap_align.toml is a bad config value, as get_align_config's are.
        from_config = layout is None and align_config.layout is not None
        raise typer.Exit(1 if from_config else 2) from e

    with layout_context as layout_path:
        success = align_keymap_with_layout(
            keymap,
            layout_path,
            output,
            debug,
            indent_size=align_config.indent_size,
            padding=align_config.padding,
        )
    raise typer.Exit(0 if success else 1)


@layouts_app.command('list', epilog=LAYOUTS_LIST_EPILOG)
def list_layouts() -> None:
    """Print every bundled layout, one per line: the name --layout accepts, its key count and its description."""
    for name in get_bundled_layout_names():
        description, keys = describe_bundled_layout(name)
        print(f'{name}\t{keys} keys\t{description}')


@app.command(rich_help_panel='Manage', epilog=UPDATE_EPILOG)
def update(
    check_only: Annotated[bool, typer.Option('--check', help='Report whether an update is available without installing it.')] = False,
) -> None:
    """Update keymap-align to the latest release."""
    run_update(UPDATE_CONFIG, check_only=check_only)


if __name__ == '__main__':
    app()
