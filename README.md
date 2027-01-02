# keymap-align

ZMK keymap alignment tool for custom mechanical keyboards. Parses `.keymap` files and aligns bindings according to physical keyboard layout definitions, producing consistently formatted keymaps.

## Overview

keymap-align reads ZMK keymap files and a JSON layout definition, then reformats the `bindings = <...>` blocks so that each key binding aligns to its physical column position on the keyboard. This makes keymaps easier to read and maintain across different layer definitions.

A binding starts at each token beginning with `&`, and takes every token after it as a parameter until the next binding starts. So `&kp A`, `&trans` and `&lt 1 SPACE` are each one binding, whatever behavior they name.

- A name the keymap file itself `#define`s to a binding, such as `#define XXX &none`, also starts a binding. A name defined in an included file is read as a parameter.
- A parameter that is itself a behavior, as in `&hmr &caps_word RALT`, stays inside its binding only for the behaviors named in `MULTI_PARAM_BEHAVIORS` in `src/keymap_align/align.py`. Under any other behavior it starts a binding of its own.

## Installation

```bash
uv tool install keymap-align
```

`keymap-align update` installs the newest release.

## Quick Start

```bash
# Align a keymap in place, using a board that ships with the tool
keymap-align format -k config/corne.keymap --layout corne42

# Use a layout file of your own, and write to a separate file
keymap-align format -k config/glove80.keymap -l my_layout.json -o aligned.keymap

# Debug mode: show the layout and each layer's grid without writing
keymap-align format -k config/piantor.keymap --layout piantor --debug
```

`keymap-align layouts list` prints the boards that ship with the tool, one per line: the name `--layout` takes, its key count and its description, separated by tabs.

## Config File

A `keymap_align.toml` saves passing the layout on every run:

```toml
layout = "corne42"   # a bundled board name, or a path to a layout JSON file
indent_size = 4      # spaces before each binding row
padding = 2          # spaces between columns
```

- The search starts in the keymap file's directory and walks up to the git root, or to the filesystem root outside a repository. The working directory plays no part.
- A `layout` value containing `/` or `\`, or ending in `.json`, is a path. A relative path resolves against the config file's directory. Any other value is a bundled board name.
- `--layout` or `--layout-file` beats the config file. Passing both is a usage error, exit 2.
- `indent_size` and `padding` are set only here. No flag sets them.
- `indent_size` is a whole number of at least 0, and `padding` one of at least 1. Any other value stops the run with exit 1.
- A config file that cannot be read or parsed prints a warning when `--layout` or `--layout-file` names the layout, and the run continues without it. With neither flag, the run stops with exit 1 and names the file.

The search lets an editor formatter pass nothing but the keymap. For conform.nvim:

```lua
keymap_align = {
  command = 'keymap-align',
  args = { 'format', '-k', '$FILENAME' },
  stdin = false,
},
```

## Layout JSON Format

Layout files define the physical key matrix using `"X"` for key positions and `"-"` for empty spaces:

```json
{
  "name": "Corne 42 Layout",
  "layout": [
    ["X", "X", "X", "X", "X", "X", "-", "-", "X", "X", "X", "X", "X", "X"],
    ["X", "X", "X", "X", "X", "X", "-", "-", "X", "X", "X", "X", "X", "X"],
    ["X", "X", "X", "X", "X", "X", "-", "-", "X", "X", "X", "X", "X", "X"],
    ["-", "-", "-", "-", "X", "X", "X", "X", "X", "X", "-", "-", "-", "-"]
  ]
}
```

Every row needs the same number of cells, so write each gap as a `"-"`, at the end of a row too.

The bundled boards are files in this format in `src/keymap_align/layouts/`. Adding a file there adds a board, named by the file stem.

## How It Works

1. **Parse**: Find each layer node inside the keymap's `keymap { … }` node, and read its `bindings` array
2. **Structure**: Place each layer's bindings, in order, into the layout's `"X"` cells
3. **Calculate**: Give each column the width of its widest binding across all layers, plus `padding`
4. **Rewrite**: Replace the text between each array's `<` and `>` with the aligned rows. Each row is indented `indent_size` spaces, and the closing `>` goes on its own line at the indentation of the line holding `bindings`

Everything outside those arrays is kept byte for byte: comments, blank lines, node names, `display-name`, and every other property, such as `sensor-bindings`. A layer with fewer bindings than the layout has keys gets a blank cell for each one missing, as long as another layer fills the layout. Each such layer gets a warning on stderr, and the result line counts them.

A run exits 1 and writes nothing when the keymap does not fit the layout, or cannot be rewritten without losing text:

- a layer holds more bindings than the layout has keys;
- every layer holds fewer bindings than the layout has keys, so the keymap is for another board;
- a `bindings` array holds a comment, or a token that does not belong to any binding, such as an undefined macro name before the first `&`;
- two layer nodes share a name;
- a `bindings` property holds more than one `< >` array.

## Project Structure

```text
keymap-align/
├── src/keymap_align/
│   ├── align.py            # Parsing, column widths and the in-place rewrite
│   ├── cli.py              # CLI entry point
│   ├── config.py           # keymap_align.toml discovery and loading
│   ├── layout_resolver.py  # Flag and config precedence, bundled board lookup
│   └── layouts/            # Bundled board layouts, one JSON file each
└── tests/
    ├── layouts/            # Test layout files
    ├── simple_tests/       # Simple test keymaps
    └── test_keymaps/
        ├── correct/        # Reference output files, compared byte for byte
        └── misaligned/     # Test input files
```

## Development

```bash
git clone https://github.com/datapointchris/keymap-align
cd keymap-align
uv sync --all-groups
uv run pre-commit install  # every git commit then runs all the hooks

# Run tests
uv run pytest

# Code quality
uv run ruff check src/
uv run ruff format src/
uv run mypy src/
```

## License

MIT License
