"""Config file discovery and loading for keymap-align."""

import datetime as dt
import json
import os
import subprocess  # nosec B404
import tomllib
from dataclasses import dataclass
from pathlib import Path

from keymap_align.layout_resolver import is_file_path

# Default configuration values
DEFAULT_INDENT_SIZE = 4
DEFAULT_PADDING = 2


@dataclass
class AlignConfig:
    """Configuration for keymap alignment."""

    layout: str | None = None
    indent_size: int = DEFAULT_INDENT_SIZE
    padding: int = DEFAULT_PADDING


def file_error_in_words(error: Exception) -> str:
    """Say why a file could not be read or written, without the errno or codec detail `str(error)` carries."""
    if isinstance(error, UnicodeDecodeError):
        return f'it is not {error.encoding} text'
    if isinstance(error, OSError) and error.strerror:
        return error.strerror
    return str(error)


def get_git_root(start_path: Path) -> Path | None:
    """Get the git repository root for a path, if it exists."""
    try:
        result = subprocess.run(  # nosec B603, B607
            ['git', 'rev-parse', '--show-toplevel'],
            cwd=start_path,
            capture_output=True,
            text=True,
            check=True,
        )
        return Path(result.stdout.strip())
    except (subprocess.CalledProcessError, OSError):
        return None


def find_config_file(start_path: Path) -> Path | None:
    """Search up directory tree for keymap_align.toml.

    Stops at git root or filesystem root.

    Args:
        start_path: Directory to start searching from

    Returns:
        Path to config file if found, None otherwise
    """
    start_path = start_path.resolve()
    git_root = get_git_root(start_path)

    current = start_path
    while True:
        config_path = current / 'keymap_align.toml'
        # os.path answers False for a directory it may not search, where Path.is_file raises.
        if os.path.isfile(config_path):
            return config_path

        # Stop at git root if we have one
        if git_root and current == git_root:
            break

        # Stop at filesystem root
        parent = current.parent
        if parent == current:
            break

        current = parent

    return None


def load_config(config_path: Path) -> dict:
    """Load and parse keymap_align.toml.

    Args:
        config_path: Path to the config file

    Returns:
        Parsed config dictionary

    Raises:
        FileNotFoundError: If config file doesn't exist
        tomllib.TOMLDecodeError: If config file is invalid TOML
    """
    with config_path.open('rb') as f:
        return tomllib.load(f)


def resolve_config_layout(config: dict, config_path: Path) -> str | None:
    """Resolve layout value from config.

    If layout is a relative path, resolve relative to config file location.
    If layout is a name (no path separators), return as-is (bundled lookup).

    Args:
        config: Parsed config dictionary
        config_path: Path to the config file (for resolving relative paths)

    Returns:
        Layout value (name or resolved path), or None if not specified
    """
    layout = config.get('layout')
    if layout is None:
        return None

    if is_file_path(layout):
        # It's a path - resolve relative to config file location
        layout_path = Path(layout)
        if not layout_path.is_absolute():
            layout_path = config_path.parent / layout_path
        return str(layout_path.resolve())

    # It's a bundled layout name - return as-is
    return layout


def as_written(value: object) -> str:
    """Render a parsed config value close to how TOML spells it, so text shows quotes and a bare date none."""
    if isinstance(value, dt.date | dt.time):
        return value.isoformat()
    return json.dumps(value, ensure_ascii=False, default=str)


def whole_number(config: dict, key: str, default: int, least: int) -> int:
    """Return `config[key]` or `default`, raising ValueError for anything but an int of at least `least`."""
    value = config.get(key, default)
    # bool is a subclass of int, so isinstance would let `padding = true` through as 1.
    if type(value) is not int or value < least:
        raise ValueError(f'{key} must be a whole number of at least {least}, got {as_written(value)}.')
    return value


def get_align_config(config: dict, config_path: Path | None) -> AlignConfig:
    """Build AlignConfig from parsed config dictionary.

    Args:
        config: Parsed config dictionary
        config_path: Path to the config file (for resolving relative paths)

    Returns:
        AlignConfig with values from config or defaults

    Raises:
        ValueError: If a value is the wrong type or too small
    """
    if not isinstance(config.get('layout', ''), str):
        raise ValueError(f'layout must be a board name or a path in quotes, got {as_written(config["layout"])}.')
    layout = resolve_config_layout(config, config_path) if config_path else config.get('layout')

    return AlignConfig(
        layout=layout,
        indent_size=whole_number(config, 'indent_size', DEFAULT_INDENT_SIZE, least=0),
        # Without a space between columns, the widest binding in one runs into the next.
        padding=whole_number(config, 'padding', DEFAULT_PADDING, least=1),
    )
