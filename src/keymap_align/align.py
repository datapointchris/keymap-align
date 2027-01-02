import json
import os
import re
import shlex
import sys
import uuid
from dataclasses import dataclass
from pathlib import Path

from keymap_align.config import DEFAULT_INDENT_SIZE
from keymap_align.config import DEFAULT_PADDING
from keymap_align.config import file_error_in_words
from keymap_align.layout_resolver import LAYOUT_FILE_SAMPLE
from keymap_align.layout_resolver import describe_bundled_layout
from keymap_align.layout_resolver import get_bundled_layout_names


@dataclass(frozen=True)
class Palette:
    """The escape codes `--debug` output is colored with, each an empty string where color is off."""

    RESET: str = ''
    GREEN: str = ''
    BLUE: str = ''
    ORANGE: str = ''
    RED: str = ''
    YELLOW: str = ''
    CYAN: str = ''
    BOLD: str = ''
    PURPLE: str = ''
    MAGENTA: str = ''
    GRAY: str = ''


ANSI_PALETTE = Palette(
    RESET='\033[0m',
    GREEN='\033[92m',
    BLUE='\033[94m',
    ORANGE='\033[38;5;208m',
    RED='\033[91m',
    YELLOW='\033[93m',
    CYAN='\033[96m',
    BOLD='\033[1m',
    PURPLE='\033[95m',
    MAGENTA='\033[38;5;198m',
    GRAY='\033[90m',
)
PLAIN_PALETTE = Palette()


def palette_for(stream, environ=os.environ):
    """Return the palette for text written to `stream`: color only on a terminal, and never under NO_COLOR.

    NO_COLOR is the user's preference, so it wins. FORCE_COLOR overrides only the terminal
    check, for a pager run with -R. A dumb terminal renders no escapes.
    """
    if environ.get('NO_COLOR'):
        return PLAIN_PALETTE
    if environ.get('FORCE_COLOR'):
        return ANSI_PALETTE
    if environ.get('TERM') == 'dumb':
        return PLAIN_PALETTE
    return ANSI_PALETTE if stream.isatty() else PLAIN_PALETTE


DIMMED_BEHAVIORS = {'&none', '&trans'}
KEYPRESS_BEHAVIORS = {'&kp'}
STOCK_ZMK_BEHAVIORS = {
    '&lt',
    '&mt',
    '&mo',
    '&to',
    '&tog',
    '&sl',
    '&sk',
    '&caps_word',
    '&bt',
    '&rgb_ug',
    '&sys_reset',
    '&bootloader',
    '&out',
    '&mkp',
    '&mmv',
    '&msc',
    '&mwh',  # Mouse behaviors
    '&td',
    '&key_repeat',
    '&gresc',
    '&sticky_key',  # Other stock behaviors
}


@dataclass(frozen=True)
class ParameterShape:
    """How many parameters a behavior takes, and the parameter positions where a behavior may sit."""

    count: int
    behavior_positions: frozenset[int]


BEHAVIOR_IN_EITHER_POSITION = ParameterShape(count=2, behavior_positions=frozenset({0, 1}))
BEHAVIOR_IN_FIRST_POSITION = ParameterShape(count=2, behavior_positions=frozenset({0}))

# The behaviors whose parameters may themselves be behaviors. Every other behavior's
# binding ends at the next token starting with `&`.
MULTI_PARAM_BEHAVIORS = {
    '&hmr': BEHAVIOR_IN_EITHER_POSITION,
    '&hml': BEHAVIOR_IN_EITHER_POSITION,
    '&hmrt': BEHAVIOR_IN_EITHER_POSITION,
    '&hmlt': BEHAVIOR_IN_EITHER_POSITION,
    '&ltl': BEHAVIOR_IN_FIRST_POSITION,
    '&ltr': BEHAVIOR_IN_FIRST_POSITION,
    '&td': BEHAVIOR_IN_FIRST_POSITION,
}


def get_behavior_color(behavior, colors):
    if not behavior.startswith('&'):
        return colors.RESET

    behavior_name = behavior.split()[0].lower()

    if behavior_name in DIMMED_BEHAVIORS:
        return colors.GRAY
    if behavior_name in KEYPRESS_BEHAVIORS:
        return colors.ORANGE
    if behavior_name in STOCK_ZMK_BEHAVIORS:
        return colors.PURPLE
    # Custom/user-defined behaviors (home row mods, custom macros, etc.)
    return colors.MAGENTA


def extract_bindings_from_content(bindings_content, binding_macros=frozenset()):
    """Split a bindings array's text into bindings, each starting at an `&behavior` or a name in `binding_macros`."""
    if not bindings_content:
        return []

    content = re.sub(r'//.*$', '', bindings_content, flags=re.MULTILINE)
    content = re.sub(r'/\*.*?\*/', '', content, flags=re.DOTALL)
    tokens = [token.rstrip('>;') for token in content.split() if token.rstrip('>;')]
    return parse_tokens_into_bindings(tokens, binding_macros)


def parse_tokens_into_bindings(tokens, binding_macros):
    bindings = []
    i = 0

    while i < len(tokens):
        if tokens[i].startswith('&') or tokens[i] in binding_macros:
            binding_parts = [tokens[i]]
            behavior = binding_parts[0].lower()
            i += 1

            if behavior in MULTI_PARAM_BEHAVIORS:
                i = handle_multi_param_behavior(tokens, i, binding_parts, binding_macros)
            else:
                i = handle_standard_behavior(tokens, i, binding_parts, binding_macros)

            bindings.append(' '.join(binding_parts))
        else:
            i += 1

    return bindings


def handle_multi_param_behavior(tokens, i, binding_parts, binding_macros):
    """Collect the parameters of a behavior in MULTI_PARAM_BEHAVIORS, as its ParameterShape allows."""
    shape = MULTI_PARAM_BEHAVIORS[binding_parts[0].lower()]
    max_params = shape.count
    param_count = 0

    while i < len(tokens) and param_count < max_params:
        if tokens[i] in binding_macros:
            break
        if tokens[i].startswith('&'):
            if param_count in shape.behavior_positions:
                binding_parts.append(tokens[i])
                i += 1
                param_count += 1

                # If this behavior parameter has its own parameter, include it
                # but only if we're still under the max params and the next token isn't a behavior
                if param_count < max_params and i < len(tokens) and not tokens[i].startswith('&'):
                    binding_parts.append(tokens[i])
                    i += 1
                    param_count += 1
            else:
                break  # This is the next binding
        else:
            binding_parts.append(tokens[i])
            i += 1
            param_count += 1

    return i


def handle_standard_behavior(tokens, i, binding_parts, binding_macros):
    """Handle standard behaviors with simple parameters."""
    while i < len(tokens) and not tokens[i].startswith('&') and tokens[i] not in binding_macros:
        binding_parts.append(tokens[i])
        i += 1

    return i


class KeymapError(ValueError):
    """A keymap the aligner cannot rewrite without losing or misplacing text."""


@dataclass
class Layer:
    """A child node of the `keymap` node that holds a `bindings = < … >` array.

    `start` and `end` bound the text between the array's `<` and `>`, which is the only
    text a rewrite replaces. `indent` is the leading whitespace of the line holding
    `bindings`, where the rewritten `>` goes.
    """

    name: str
    display_name: str | None
    bindings: list[str]
    start: int
    end: int
    indent: str


COMMENT_OR_STRING = re.compile(r'//[^\n]*|/\*.*?\*/|"(?:[^"\\\n]|\\.)*"', re.DOTALL)
KEYMAP_NODE = re.compile(r'(?<![\w,.+@&#-])keymap\s*\{')
BINDINGS_PROPERTY = re.compile(r'\s*bindings\s*=\s*<')
DISPLAY_NAME_PROPERTY = re.compile(r'\s*display-name\s*=\s*"')
BINDING_MACRO = re.compile(r'^[ \t]*#[ \t]*define[ \t]+(\w+)[ \t]+&', re.MULTILINE)


def blank_comments_and_strings(text):
    """Return `text` with every comment, and every string between its quotes, turned to spaces.

    Newlines stay, so an offset into the result is the same offset into `text`. A brace,
    `<` or `;` inside a comment or a display-name then reads as nothing.
    """

    def blank(match):
        found = match.group(0)
        if found.startswith('"'):
            return '"' + re.sub(r'[^\n]', ' ', found[1:-1]) + '"'
        return re.sub(r'[^\n]', ' ', found)

    return COMMENT_OR_STRING.sub(blank, text)


def line_number(text, offset):
    return text.count('\n', 0, offset) + 1


def closing_brace(masked, open_brace):
    depth = 0
    for i in range(open_brace, len(masked)):
        if masked[i] == '{':
            depth += 1
        elif masked[i] == '}':
            depth -= 1
            if depth == 0:
                return i
    raise KeymapError(f'the brace on line {line_number(masked, open_brace)} is never closed. Add the }} that closes it and run again.')


def statements(masked, start, end):
    """Yield `(start, end, body)` for each property and child node directly inside `masked[start:end]`.

    A property runs to its `;`, and its body is None. A child node's statement runs to its
    opening brace, and its body is the `(start, end)` span between its braces.
    """
    statement_start = start
    i = start
    while i < end:
        char = masked[i]
        if char == '{':
            close = closing_brace(masked, i)
            yield statement_start, i, (i + 1, close)
            i = statement_start = close + 1
            continue
        if char == ';':
            yield statement_start, i, None
            statement_start = i + 1
        i += 1


def closing_angle(masked, open_angle, end):
    """Find the `>` closing the cell array opened at `open_angle`, skipping any inside parentheses."""
    depth = 0
    for i in range(open_angle + 1, end):
        if masked[i] == '(':
            depth += 1
        elif masked[i] == ')':
            depth -= 1
        elif masked[i] == '>' and depth == 0:
            return i
    raise KeymapError(
        f'the bindings array opened on line {line_number(masked, open_angle)} is never closed. Add the > that closes it and run again.'
    )


def read_layer(keymap_content, masked, name, body_start, body_end, binding_macros):
    """Read one child node of `keymap`, or return None when it holds no `bindings` array."""
    display_name = None
    array = None
    for start, end, body in statements(masked, body_start, body_end):
        if body is not None:
            continue
        statement = masked[start:end]
        if match := DISPLAY_NAME_PROPERTY.match(statement):
            open_quote = start + match.end() - 1
            close_quote = masked.find('"', open_quote + 1, end)
            if close_quote != -1:
                display_name = keymap_content[open_quote + 1 : close_quote]
        elif match := BINDINGS_PROPERTY.match(statement):
            open_angle = start + match.end() - 1
            close_angle = closing_angle(masked, open_angle, end)
            if masked[close_angle + 1 : end].strip():
                raise KeymapError(
                    f"layer '{name}' continues its bindings past the '>' on line {line_number(masked, close_angle)}, "
                    'and the aligner reads a single < > array. Merge them into one < > array and run again.'
                )
            keyword = start + len(statement) - len(statement.lstrip())
            array = (open_angle + 1, close_angle, keyword)

    if array is None:
        return None
    array_start, array_end, keyword = array
    line = keymap_content[keymap_content.rfind('\n', 0, keyword) + 1 : keyword]
    return Layer(
        name=name,
        display_name=display_name,
        bindings=extract_bindings_from_content(keymap_content[array_start:array_end], binding_macros),
        start=array_start,
        end=array_end,
        indent=line[: len(line) - len(line.lstrip(' \t'))],
    )


def find_layers(keymap_content):
    """Return each child node of the `keymap` node that holds a `bindings` array, in file order.

    A node name is whatever precedes its opening brace, minus any label, so a name may hold
    any character devicetree allows. A name the file `#define`s to a binding, such as
    `XXX` for `&none`, is a binding of its own. Raises KeymapError when there is no `keymap`
    node, a brace or a `bindings` array is never closed, or a `bindings` property holds more
    than one array.
    """
    masked = blank_comments_and_strings(keymap_content)
    binding_macros = frozenset(BINDING_MACRO.findall(masked))
    keymap_match = KEYMAP_NODE.search(masked)
    if keymap_match is None:
        raise KeymapError(
            "no 'keymap {' node found. Check that -k names the ZMK .keymap file whose 'keymap { ... }' node holds the layers."
        )
    open_brace = keymap_match.end() - 1
    close_brace = closing_brace(masked, open_brace)

    layers = []
    for start, end, body in statements(masked, open_brace + 1, close_brace):
        if body is None:
            continue
        header = masked[start:end].split()
        name = header[-1].rsplit(':', 1)[-1] if header else ''
        body_start, body_end = body
        layer = read_layer(keymap_content, masked, name, body_start, body_end, binding_macros)
        if layer is not None:
            layers.append(layer)
    return layers


def layers_by_name(layers):
    return {layer.name: {'bindings': layer.bindings, 'display_name': layer.display_name} for layer in layers}


def extract_all_layers(keymap_content):
    """Map each layer's node name to its bindings and display-name."""
    return layers_by_name(find_layers(keymap_content))


def rerun_with_bundled_layout(keymap_file, layout_name, output_file=None, debug=False):
    """Return the `keymap-align format` command line that repeats a run with a bundled layout in place of its own."""
    command = ['keymap-align', 'format', '-k', keymap_file, '--layout', layout_name]
    if output_file:
        command += ['-o', output_file]
    if debug:
        command.append('--debug')
    return shlex.join(command)


def print_bundled_layouts_that_fit(layers, layout, keymap_file, output_file, debug):
    """When no layer holds as many bindings as `layout` has keys, print the bundled layouts sized for the keymap.

    A layer that fills the layout means the layout matches the keymap and the other layers are
    at fault, so then nothing is printed. A bundled layout fits when its key count equals the
    largest layer's binding count.
    """
    key_count = sum(row.count('X') for row in layout['layout'])
    if any(len(layer.bindings) == key_count for layer in layers):
        return
    needed = max(len(layer.bindings) for layer in layers)
    sizes = {name: describe_bundled_layout(name)[1] for name in get_bundled_layout_names()}
    fits = [name for name, keys in sizes.items() if keys == needed]
    if not fits:
        bundled = ', '.join(f'{name} has {keys}' for name, keys in sizes.items())
        print(f'No bundled layout has {needed} keys: {bundled}. A layout of your own goes in --layout-file.', file=sys.stderr)
        return
    print(f'Bundled layouts with {needed} keys:', file=sys.stderr)
    for name in fits:
        print(f'  {rerun_with_bundled_layout(keymap_file, name, output_file, debug)}', file=sys.stderr)


def layout_fault(layout):
    """Return what stops a parsed layout file from being a grid, or None when its `layout` is one."""
    if not isinstance(layout, dict) or 'layout' not in layout:
        return f"it must be a JSON object with a 'layout' field, the grid of keys, such as {LAYOUT_FILE_SAMPLE}"
    grid = layout['layout']
    if not isinstance(grid, list) or not grid or not all(isinstance(row, list) for row in grid):
        return '\'layout\' must be a list of rows, each a list of "X" and "-" cells.'
    for number, row in enumerate(grid, start=1):
        if len(row) != len(grid[0]):
            return f'row {number} has {len(row)} cells, but row 1 has {len(grid[0])}. Every row needs the same number.'
    return None


def load_layout(layout_file):
    """Return the parsed layout file, or print why it cannot be used and return None."""
    try:
        with open(layout_file) as f:
            layout = json.load(f)
    except FileNotFoundError:
        print(
            f"keymap-align: layout file '{layout_file}' not found. Check the path, "
            f'or name a bundled layout with --layout: {", ".join(get_bundled_layout_names())}.',
            file=sys.stderr,
        )
        return None
    except json.JSONDecodeError as e:
        print(f"keymap-align: invalid JSON in layout file '{layout_file}': {e}", file=sys.stderr)
        return None
    except (OSError, UnicodeDecodeError) as e:
        print(f"keymap-align: cannot read layout file '{layout_file}': {file_error_in_words(e)}", file=sys.stderr)
        return None

    fault = layout_fault(layout)
    if fault:
        print(f"keymap-align: layout file '{layout_file}': {fault}", file=sys.stderr)
        return None
    return layout


def build_layer_structure(layers, layout):
    """
    Organize layer bindings according to the keyboard layout matrix.
    """
    layout_matrix = layout['layout']
    structured_layers = {}

    for layer_name, layer_data in layers.items():
        bindings = layer_data['bindings']
        layer_rows = []
        binding_index = 0

        for row in layout_matrix:
            row_bindings = []
            for cell in row:
                if cell == 'X':
                    if binding_index < len(bindings):
                        row_bindings.append(bindings[binding_index])
                        binding_index += 1
                    else:
                        row_bindings.append(None)  # Missing binding
                else:
                    row_bindings.append(None)  # Empty position
            layer_rows.append(row_bindings)

        structured_layers[layer_name] = {'rows': layer_rows, 'display_name': layer_data['display_name']}

    return structured_layers


def calculate_column_widths(structured_layers, layout, padding=DEFAULT_PADDING):
    layout_matrix = layout['layout']
    num_columns = len(layout_matrix[0]) if layout_matrix else 0
    column_widths = [0] * num_columns

    # Find the maximum width needed for each column across all layers
    for layer_data in structured_layers.values():
        layer_rows = layer_data['rows']
        for row in layer_rows:
            for col_idx, binding in enumerate(row):
                if binding is not None:
                    column_widths[col_idx] = max(column_widths[col_idx], len(binding))

    return [width + padding for width in column_widths]


def format_binding_rows(layer_rows, column_widths, indent_size=DEFAULT_INDENT_SIZE):
    """Render one layer's grid as lines of text, each cell padded to its column's width.

    Each line starts with `indent_size` spaces. A gap or a missing binding is a blank cell.
    """
    lines = []
    for row in layer_rows:
        row_content = ' ' * indent_size
        for col_idx, binding in enumerate(row):
            row_content += (binding or '').ljust(column_widths[col_idx])
        lines.append(row_content.rstrip())
    return lines


def first_lost_token(original, realigned):
    """Return the first token of `original`, as a match, that `realigned` does not hold at the same position."""
    realigned_tokens = realigned.split()
    for index, token in enumerate(re.finditer(r'\S+', original)):
        if index >= len(realigned_tokens) or token.group(0) != realigned_tokens[index]:
            return token
    return None


def way_past_lost_token(token):
    """Return the sentence that tells a reader how to get past `token`, a token realigning would drop.

    A name gets the one condition that makes it a binding. Whether an included file defines it
    is unknown here, so the sentence does not say.
    """
    if '//' in token or '/*' in token:
        return 'Move the comment outside the < > and run again.'
    if token.isidentifier():
        return f"A bare name starts a binding only where this file has '#define {token} &...' for it."
    return 'It is neither a binding nor a parameter of the binding before it.'


def realign_bindings(keymap_content, layers, structured_layers, column_widths, layout, indent_size=DEFAULT_INDENT_SIZE):
    """Return `keymap_content` with the inside of each layer's `bindings` array realigned.

    Only the text between each array's `<` and `>` changes, and the `>` goes on its own line
    at the indentation of the line holding `bindings`. Raises KeymapError, naming every layer
    at fault, when a layer holds more bindings than the layout has keys, when every layer holds
    fewer, or when its array holds text the realigned rows would not reproduce, such as a comment.
    A keymap with no layer that fills the layout was written for another board, so padding its
    layers with blank cells would put its keys in the wrong columns.
    """
    key_count = sum(row.count('X') for row in layout['layout'])
    problems = []
    if all(len(layer.bindings) < key_count for layer in layers):
        problems = [
            f"layer '{layer.name}' holds {len(layer.bindings)} bindings, but the layout has {key_count} keys, "
            'and no layer fills it. Use a layout with as many keys as the keymap has bindings.'
            for layer in layers
        ]
    pieces = []
    cursor = 0
    for layer in layers:
        if len(layer.bindings) > key_count:
            problems.append(
                f"layer '{layer.name}' holds {len(layer.bindings)} bindings, but the layout has {key_count} keys. "
                f'Remove {len(layer.bindings) - key_count} of its bindings, or use a layout with {len(layer.bindings)} keys.'
            )
            continue
        rows = format_binding_rows(structured_layers[layer.name]['rows'], column_widths, indent_size)
        realigned = '\n' + '\n'.join(rows) + '\n' + layer.indent
        lost = first_lost_token(keymap_content[layer.start : layer.end], realigned)
        if lost is not None:
            problems.append(
                f"layer '{layer.name}' holds '{lost.group(0)}' on line {line_number(keymap_content, layer.start + lost.start())} "
                f'inside its bindings, which realigning would drop. {way_past_lost_token(lost.group(0))}'
            )
            continue
        pieces.append(keymap_content[cursor : layer.start])
        pieces.append(realigned)
        cursor = layer.end

    if problems:
        raise KeymapError('\n'.join(problems))
    pieces.append(keymap_content[cursor:])
    return ''.join(pieces)


def visual_debug_print_layout(layout, colors):
    """Print keyboard layout structure for human inspection."""
    print(f'\n{colors.GREEN}{colors.BOLD}{"=" * 70}')
    print('ZMK KEYMAP ALIGNMENT DEBUG')
    print(f'{"=" * 70}{colors.RESET}')

    print(f'\n{colors.CYAN}KEYBOARD LAYOUT INFORMATION{colors.RESET}')
    print('─' * 50)

    layout_matrix = layout['layout']
    rows = len(layout_matrix)
    columns = len(layout_matrix[0]) if layout_matrix else 0
    total_keys = sum(sum(1 for cell in row if cell == 'X') for row in layout_matrix)

    print(f'  Layout name: {colors.YELLOW}{layout.get("name", "Unknown")}{colors.RESET}')
    print(f'  Dimensions:  {colors.YELLOW}{rows} rows x {columns} columns{colors.RESET}')
    print(f'  Total keys:  {colors.YELLOW}{total_keys}{colors.RESET}')

    print(f'\n{colors.CYAN}LAYOUT MATRIX{colors.RESET} (X = key position, - = empty)')
    print('─' * 50)

    for row_idx, row in enumerate(layout_matrix):
        row_display = []
        for col_idx, cell in enumerate(row):
            if cell == 'X':
                row_display.append(f'{colors.GREEN}[{col_idx:2d}]{colors.RESET}')
            else:
                row_display.append('    ')
        print(f'  Row {row_idx:2d}: ' + ' '.join(row_display))


def visual_debug_print_layer_bindings(layers, layout, column_widths, colors):
    """Print layer bindings in keyboard layout matrix format."""
    print(f'\n{colors.CYAN}COLUMN WIDTHS{colors.RESET}')
    print('─' * 50)
    print('  Col: ' + ' '.join(f'{i:2d}' for i in range(len(column_widths))))
    print('  Width: ' + ' '.join(f'{width:2d}' for width in column_widths))

    print(f'\n{colors.CYAN}LAYER BINDINGS LAYOUT{colors.RESET}')
    print('─' * 50)

    layout_matrix = layout['layout']

    for layer_name, layer_data in layers.items():
        bindings = layer_data['bindings']
        display_name = layer_data['display_name']
        layer_title = f'Layer: {layer_name}'
        if display_name:
            layer_title += f' ("{display_name}")'

        print(f'\n  {colors.BLUE}{colors.BOLD}{layer_title}{colors.RESET}')
        print(f'     Total bindings: {colors.YELLOW}{len(bindings)}{colors.RESET}')

        # Calculate layer-specific column widths for compact display
        layer_column_widths = calculate_layer_column_widths(layout_matrix, bindings)

        # Display the layer with proper visual alignment
        print_layer_with_alignment(layout_matrix, bindings, layer_column_widths, colors)


def calculate_layer_column_widths(layout_matrix, bindings):
    """Calculate column widths optimized for a single layer."""
    layer_column_widths = [0] * len(layout_matrix[0])
    binding_index = 0

    for row in layout_matrix:
        for col_idx, cell in enumerate(row):
            if cell == 'X' and binding_index < len(bindings):
                binding = bindings[binding_index]
                layer_column_widths[col_idx] = max(layer_column_widths[col_idx], len(binding) + 2)
                binding_index += 1

    return layer_column_widths


def print_layer_with_alignment(layout_matrix, bindings, layer_column_widths, colors):
    """Print a single layer with proper visual keyboard alignment."""
    binding_index = 0

    for row_idx, row in enumerate(layout_matrix):
        if not any(cell == 'X' for cell in row):
            continue  # Skip rows with no bindings

        row_display = []
        for col_idx, cell in enumerate(row):
            if cell == 'X':
                if binding_index < len(bindings):
                    binding = bindings[binding_index]
                    colored_binding = colorize_binding(binding, colors)
                    display_text = f'[{colored_binding}]'
                    # Account for color codes in padding calculation
                    color_len = len(colored_binding) - len(binding)
                    padded_text = display_text.ljust(layer_column_widths[col_idx] + color_len)
                    row_display.append(padded_text)
                    binding_index += 1
                else:
                    empty_text = f'[{colors.RED}---{colors.RESET}]'
                    color_len = len(empty_text) - len('[---]')
                    padded_text = empty_text.ljust(layer_column_widths[col_idx] + color_len)
                    row_display.append(padded_text)
            else:
                row_display.append(' ' * layer_column_widths[col_idx])

        print(f'     Row {row_idx:2d}: ' + ''.join(row_display).rstrip())


def colorize_binding(binding, colors):
    """Apply appropriate color to a binding for display."""
    if not binding.startswith('&'):
        return binding

    parts = binding.split()
    behavior_color = get_behavior_color(binding, colors)

    if len(parts) > 1:
        return f'{behavior_color}{parts[0]}{colors.RESET} {" ".join(parts[1:])}'
    return f'{behavior_color}{binding}{colors.RESET}'


def visual_debug_print_formatted_layers(structured_layers, column_widths, colors, indent_size=DEFAULT_INDENT_SIZE):
    """Print formatted layers with colored output for debugging."""
    print(f'\n{colors.CYAN}FORMATTED LAYERS OUTPUT{colors.RESET}')
    print('─' * 50)

    for layer_name, layer_data in structured_layers.items():
        rows = format_binding_rows(layer_data['rows'], column_widths, indent_size)

        print(f'\n{colors.BLUE}{layer_name}{colors.RESET}')
        print_colored_bindings('\n'.join(row.strip() for row in rows), colors)


def print_colored_bindings(clean_bindings, colors):
    """Print bindings with each one colored by `colorize_binding`."""
    behavior_pattern = r'&\w+(?:\s+[^&\s]+(?:\s+[^&\s]+)*)?'

    for line in clean_bindings.split('\n'):
        if line.strip():
            colored_line = re.sub(behavior_pattern, lambda match: colorize_binding(match.group(0), colors), line)
            print(f'  {colored_line}')


def write_whole(target_file, content):
    """Put `content` at `target_file` whole, by writing a temp file beside it and renaming it into place.

    Opening the keymap itself for writing would empty it first, so an interrupted or failed
    write would leave it truncated. The target is resolved first, so a symlinked keymap keeps
    its link and the file it points at is replaced. The temp has a unique name in the target's
    directory, so the rename never crosses a filesystem and two runs never share a temp. It is
    opened with the mode an ordinary write gets, and removed when anything fails.
    """
    target = Path(target_file).resolve()
    temp = target.with_name(f'{target.name}.{uuid.uuid4().hex}')
    descriptor = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666)
    try:
        with os.fdopen(descriptor, 'w') as f:
            f.write(content)
        os.replace(temp, target)
    except BaseException:
        temp.unlink(missing_ok=True)
        raise


def align_keymap_with_layout(
    keymap_file,
    layout_file,
    output_file=None,
    debug=False,
    indent_size=DEFAULT_INDENT_SIZE,
    padding=DEFAULT_PADDING,
):
    """Align keymap bindings according to keyboard layout.

    Only the inside of each layer's `bindings` array is rewritten. A keymap that cannot be
    rewritten without losing text gets each problem printed to stderr, nothing written, and a
    return of False.

    Args:
        keymap_file: Path to the keymap file
        layout_file: Path to the layout JSON file
        output_file: Optional output file path (default: modify in place)
        debug: Print the layout and each layer's grid; write nothing
        indent_size: Number of spaces before each binding row (default 4)
        padding: Number of spaces between columns (default 2)
    """
    layout = load_layout(layout_file)
    if layout is None:
        return False

    try:
        keymap_content = Path(keymap_file).read_text()
    except FileNotFoundError:
        print(f"keymap-align: keymap file '{keymap_file}' not found. Check the path given to -k.", file=sys.stderr)
        return False
    except (OSError, UnicodeDecodeError) as e:
        print(f"keymap-align: cannot read keymap file '{keymap_file}': {file_error_in_words(e)}", file=sys.stderr)
        return False

    try:
        layers = find_layers(keymap_content)
    except KeymapError as e:
        print(f'keymap-align: {e}', file=sys.stderr)
        return False
    if not layers:
        print(
            "keymap-align: no layers found in keymap file. A layer is a node inside 'keymap { }' "
            "with a 'bindings = < ... >;' property. Add one and run again.",
            file=sys.stderr,
        )
        return False

    names = [layer.name for layer in layers]
    duplicates = sorted({name for name in names if names.count(name) > 1})
    if duplicates:
        print(
            f'keymap-align: more than one layer node is named {", ".join(duplicates)}. '
            'Rename them so each layer node has its own name, then run again.',
            file=sys.stderr,
        )
        return False

    layer_data = layers_by_name(layers)
    structured_layers = build_layer_structure(layer_data, layout)
    column_widths = calculate_column_widths(structured_layers, layout, padding)

    if debug:
        colors = palette_for(sys.stdout)
        visual_debug_print_layout(layout, colors)
        visual_debug_print_layer_bindings(layer_data, layout, column_widths, colors)
        visual_debug_print_formatted_layers(structured_layers, column_widths, colors, indent_size)

    try:
        output_content = realign_bindings(keymap_content, layers, structured_layers, column_widths, layout, indent_size)
    except KeymapError as e:
        for problem in str(e).splitlines():
            print(f'keymap-align: {problem}', file=sys.stderr)
        print('Nothing was written.', file=sys.stderr)
        print_bundled_layouts_that_fit(layers, layout, keymap_file, output_file, debug)
        return False

    key_count = sum(row.count('X') for row in layout['layout'])
    short_layers = [layer for layer in layers if len(layer.bindings) < key_count]
    for layer in short_layers:
        print(
            f"keymap-align: layer '{layer.name}' holds {len(layer.bindings)} bindings, but the layout has {key_count} keys. "
            f'Its last {key_count - len(layer.bindings)} keys are left blank.',
            file=sys.stderr,
        )

    if debug:
        return True

    target_file = output_file or keymap_file

    try:
        write_whole(target_file, output_content)
    except OSError as e:
        print(f"keymap-align: cannot write '{target_file}': {file_error_in_words(e)}", file=sys.stderr)
        return False

    # stdout carries no data for format, so the one result line goes to stderr with every other message.
    short = ''
    if short_layers:
        noun = 'layer' if len(short_layers) == 1 else 'layers'
        short = f", with {len(short_layers)} {noun} short of the layout's {key_count} keys"
    if output_file is None and output_content == keymap_content:
        print(f'keymap-align: {keymap_file} already aligned{short}', file=sys.stderr)
    else:
        print(f'keymap-align: aligned {target_file}{short}', file=sys.stderr)
    return True
