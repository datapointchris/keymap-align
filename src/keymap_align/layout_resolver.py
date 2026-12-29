"""Layout resolution for keymap-align.

Handles bundled layouts and layout path resolution.
"""

import contextlib
import importlib.resources
import json
from pathlib import Path


def get_bundled_layout_names() -> list[str]:
    """Return list of bundled layout names (without .json extension)."""
    layouts_package = importlib.resources.files('keymap_align.layouts')
    names = [item.name[:-5] for item in layouts_package.iterdir() if item.name.endswith('.json')]
    return sorted(names)


def describe_bundled_layout(name: str) -> tuple[str, int]:
    """Return a bundled layout's `name` field and its key count, the `"X"` cells in its grid."""
    layout_file = importlib.resources.files('keymap_align.layouts').joinpath(f'{name}.json')
    data = json.loads(layout_file.read_text())
    keys = sum(row.count('X') for row in data['layout'])
    return data.get('name', ''), keys


def bundled_layout_path(name: str) -> contextlib.AbstractContextManager[Path]:
    """Return a context manager yielding a filesystem path to a bundled layout.

    The path is valid only inside the `with` block. A package imported from a zip has no
    file on disk, so `importlib.resources.as_file` writes a temporary copy for the block
    and deletes it when the block exits.

    Args:
        name: Layout name without .json extension (e.g., 'corne42')

    Raises:
        ValueError: If layout name is not found in bundled layouts
    """
    layout_file = importlib.resources.files('keymap_align.layouts').joinpath(f'{name}.json')

    if not layout_file.is_file():
        available = get_bundled_layout_names()
        raise ValueError(f"Unknown bundled layout '{name}'. Available: {', '.join(available)}")

    return importlib.resources.as_file(layout_file)


PATH_SEPARATORS = ('/', '\\')
LAYOUT_FILE_SUFFIX = '.json'

# The smallest layout file that shows the whole shape: a key ("X"), a gap ("-") and rows of one length.
# Help and the refusal of a malformed file both quote it.
LAYOUT_FILE_SAMPLE = '{"layout": [["X", "X", "-", "X", "X"], ["X", "X", "X", "X", "X"]]}'


def is_file_path(value: str) -> bool:
    """Tell a `--layout` or config `layout` value that names a file from one that names a bundled board.

    A value is a path when it holds a path separator or ends in `.json`, and a board name otherwise.
    """
    return any(separator in value for separator in PATH_SEPARATORS) or value.endswith(LAYOUT_FILE_SUFFIX)


def resolve_layout(
    layout_arg: str | None,
    layout_file_arg: str | None,
    config_layout: str | None,
) -> contextlib.AbstractContextManager[Path]:
    """Resolve layout to a file path based on precedence rules.

    Precedence: --layout-file or --layout > config > error. The command refuses the two flags
    together, so at most one of `layout_arg` and `layout_file_arg` is given.

    A value `is_file_path` calls a path is used as a file path. Any other value is looked up
    as a bundled layout name.

    Args:
        layout_arg: Value from --layout argument (bundled name or path)
        layout_file_arg: Value from --layout-file argument (explicit file path)
        config_layout: Value from config file (bundled name or path)

    Returns:
        A context manager yielding the layout file's path, which stays valid until the
        `with` block exits. A bundled layout may be a temporary copy.

    Raises:
        ValueError: If no layout specified or layout not found
    """
    # Determine which value to use based on precedence
    if layout_file_arg is not None:
        # --layout-file is always a file path
        return contextlib.nullcontext(Path(layout_file_arg))

    if layout_arg is not None:
        value = layout_arg
    elif config_layout is not None:
        value = config_layout
    else:
        raise ValueError(
            'No layout specified. Pass --layout <name> for a bundled board '
            f'({", ".join(get_bundled_layout_names())}), --layout-file <path> for a layout JSON, '
            'or set layout in a keymap_align.toml beside the keymap.'
        )

    # Resolve the value - either as a path or bundled name
    if is_file_path(value):
        return contextlib.nullcontext(Path(value))
    return bundled_layout_path(value)
