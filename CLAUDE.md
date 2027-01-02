# keymap-align

A CLI that rewrites a ZMK `.keymap` file so each layer's bindings sit in columns matching the
keyboard's physical shape. A JSON layout marks each grid cell as a key (`"X"`) or a gap (`"-"`),
and that grid is all the tool knows about the board.

## A run rewrites only the inside of each `bindings` array

`find_layers` (`align.py`) reads the `keymap` node and each child node holding a
`bindings = < … >` property. It searches a copy of the file with every comment and string blanked
to spaces. Offsets in the copy match the original, and a brace or `<` inside a comment or a
`display-name` is not structure. A node name is whatever precedes its `{`, minus any label, so
`nav-layer` keeps its hyphen.

`realign_bindings` replaces only the text between each array's `<` and `>`. Every other byte of the
file is kept: comments, blank lines, node names, `display-name`, and properties such as
`sensor-bindings`. `tests/test_keymaps/misaligned/corne_6key_input_comments_and_properties.keymap`
holds each of those beside the layers.

Before anything is written, each array's whitespace-separated tokens are compared with those of
its realigned rows. A token the rows would not reproduce is an error, and the run writes nothing.
That catches a comment inside an array, an undefined macro name before the first `&`, and a
parameter past a multi-parameter behavior's count. The run also refuses, and writes nothing, when:

- a layer holds more bindings than the layout has keys;
- every layer holds fewer bindings than the layout has keys, because the keymap is for another board;
- two layer nodes share a name, because the layers are keyed by name;
- a `bindings` property holds more than one `< >` array.

When a layout refusal leaves no layer filling the layout, the run prints the bundled boards sized
for the largest layer. A short layer beside one that fills the layout gets a blank cell for each
binding missing. Each short layer then gets a warning on stderr, and the result line counts them.
`--debug` prints the layout
and each layer's grid, then runs the same checks, so it exits 1 wherever a real run would.

## A binding ends where the next one starts, so a behavior-valued parameter must be declared

ZMK's `bindings = < … >` is a flat token list. Nothing separates one binding from the next, so the
tokenizer starts a new binding at each token beginning with `&`. A parameter that is itself a
behavior, as in `&hmr &caps_word RALT`, would become its own binding. Every later binding in the
layer would then shift one key along.

A name the keymap file `#define`s to a binding, such as `#define XXX &none`, also starts one.
`find_layers` collects those names from the file before it reads any layer. Without them,
`&kp A XXX` is one binding with two parameters, and every later binding shifts one key back. A
name defined in an included file is not seen. The file does not carry the include path its build
resolves against. So such a name still reads as a parameter, and nothing reports it.

`MULTI_PARAM_BEHAVIORS` names the behaviors whose parameters may be behaviors. It maps each one to
a `ParameterShape`: its parameter count and the positions where a behavior parameter may sit.
`handle_multi_param_behavior` reads both from that entry, so a new behavior is one line in the
table. Apart from `&td`, the names are user-defined hold-taps, not ZMK built-ins. A keymap whose
own hold-tap takes a behavior parameter under another name misparses without an error.

`DIMMED_BEHAVIORS`, `KEYPRESS_BEHAVIORS` and `STOCK_ZMK_BEHAVIORS` only color `--debug` output.
That color is chosen once, by `palette_for`, and every debug printer takes the palette it
returns. Color goes only to a terminal. `NO_COLOR` turns it off everywhere, and `FORCE_COLOR`
turns it on for a pipe, such as a pager run with `-R`.

## Column widths are shared by every layer

Each column's width is its widest binding across all layers, plus `padding`. A key therefore sits
in the same column on every layer. Binding rows are indented `indent_size` spaces, shallower than
the `bindings = <` line above them, because a wide board's rows are long already. The closing `>`
goes on its own line at the indentation of the line holding `bindings`. No other line is
reindented.

## The layout is found from the keymap's directory, not the working directory

The layout comes from `--layout-file` or `--layout`, then from the `layout` key of the nearest
`keymap_align.toml`. `format` exits 2 for what the command line got wrong: the two flags together,
no layout from any source, an unknown board from `--layout`, or a bundled board name given to
`--layout-file`. An unknown board named by the config file exits 1, like any other bad config
value. The config search starts in the keymap file's directory and walks up to the
git root, or to the filesystem root outside a repository. That lets an editor formatter such as
conform.nvim pass nothing but `format -k`, from whatever directory the editor runs in.

- A `--layout` or config value is a path when it contains `/` or `\` or ends in `.json`, and a
  bundled board name otherwise. `is_file_path` in `layout_resolver.py` owns that rule.
  `config.py` calls it, and the `--layout` help is built from its constants.
- A path in the config file resolves against the config file's directory. A path on the command
  line resolves against the working directory.
- `indent_size` and `padding` come only from the config file. No flag sets them.
- A config file that cannot be read or parsed prints a warning to stderr when a flag names the
  layout, and the run continues without it. With no layout flag, the file was the only layout
  source, so the run stops with exit 1 and names the file. A value of the wrong type stops the
  run with exit 1, in `get_align_config`.
- `layout_fault` in `align.py` refuses a layout file whose rows differ in length, because every
  column width is indexed by the first row.

## A bundled board is a file, and nothing else registers it

Each JSON file in `src/keymap_align/layouts/` is one board, named by its file stem. `--layout` and
`layouts list` read that directory through `importlib.resources`, so adding a file adds a board.
`resolve_layout` returns a context manager rather than a path. A package imported from a zip has
no layout file on disk, so the path is a temporary copy that exists only inside the `with` block.
The aligner reads `layout`, and reads `name` only for `--debug`. `layouts list` prints `name`
and the count of `"X"` cells beside each board, tab-separated after the board name. The `key_positions` grid in the
bundled files is read by nothing.

## The golden tests compare bytes, and one input is already aligned

- pytest is in the `dev` dependency group, which a plain `uv sync` installs, so `uv run pytest` works in a fresh
  checkout. CI runs the same command.
- The exact-match tests compare output byte for byte against `tests/test_keymaps/correct/`, at the
  default `indent_size` and `padding`. A change to either default, or to any output formatting,
  means regenerating those references. Test output lands in the gitignored
  `tests/test_keymaps/test_output/`, which is where to diff a failing match.
- An input in `misaligned/` that has a reference in `correct/` holds the same bindings with the
  array contents laid out differently. `glove80_input_badly_aligned.keymap` varies the layout per layer: single
  spaces, tabs, rows split mid-row, and two keyboard rows on one line. Everything outside the
  arrays matches the reference byte for byte, because the aligner keeps it as it is.
- `test_format_without_output_rewrites_the_keymap_in_place` aligns a copy of its input in
  `tmp_path`. No test writes to a fixture.
- `get_test_file` skips a test whose fixture is missing, so a renamed fixture turns its tests into
  skips rather than failures.

## The lint, hook and CI configuration is generated outside this repo

A file whose first line marks it managed or stamps a toolchain version is generated from a template
kept outside this repo. `.pre-commit-config.yaml` and `.github/workflows/validate.yml` are two. A
hand edit there is overwritten by the next regeneration. A repo-specific hook goes in a section
marked `# > custom:`, which regeneration keeps.

In `pyproject.toml`, the tool keys in the `managed` record at the bottom belong to the same
template, and a key absent from that record is this project's. The ruff dev pin is held to the
release the ruff hook runs.
