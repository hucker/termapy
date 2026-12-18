"""Title-bar rendering for the TUI App.

The title bar carries three live indicators: the current config name
(center button), the port + connection state (left button), and the
script/proto-mode markers (right buttons).  Tooltips and color
update on cfg load, on connect/disconnect, and on serial-line
changes.  Previously lived as four ``_*`` methods on
``SerialTerminal`` in ``app.py``; extracted here so the title-bar
surface is a named subsystem in the filesystem.

Each function takes the app as its first argument and reaches widget
state via ``app.query_one(...)``.  ``SerialTerminal`` keeps thin
method stubs (``self._update_title`` etc.) that delegate -- those
let internal call sites stay unchanged.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING

from rich.text import Text
from textual.color import Color, ColorParseError, rgb_to_lab
from textual.containers import Horizontal
from textual.css.query import NoMatches
from textual.widgets import Button

from termapy.defaults import cfg_value
from termapy.plugins.capabilities import DISCONNECTED

# Mirror of app.py's SHUTDOWN_RACE for the same reason capture_view
# has one -- widget-touching code in here must swallow the Textual
# teardown race the same way.
SHUTDOWN_RACE: tuple[type[BaseException], ...] = (NoMatches, RuntimeError)

if TYPE_CHECKING:
    from termapy.app import SerialTerminal
    from termapy.port_control import ChipFacts

DEFAULT_BORDER_COLOR = "blue"
"""What the title bar and the output border are drawn in when ``border_color`` is empty."""

# The title bar's buttons by id and their colors, the one home for them: the
# bar behind them is the user's border_color, so apply_border_color draws each
# through distinct_from.  A "$name" is a theme variable.
TITLE_BUTTON_COLORS: dict[str, str] = {
    "btn-exit": "crimson",
    "btn-help": "$primary",
    "btn-cfg": "dodgerblue",
    "btn-scripts": "dodgerblue",
    "btn-proto": "dodgerblue",
    "btn-update": "$warning",
    "title-center": "dodgerblue",
}

# The port and connection buttons wear the connection's state.
CONNECTION_COLORS: dict[str, str] = {
    "connected": "green",
    "disconnected": "red",
    "retry": "darkorange",
}

BLEND_DISTANCE = 40.0
"""How far apart a button and the bar behind it must look (CIE76 delta E).

Measured on renders: crimson Exit on a red bar (35) is hard to pick out,
red Disconnected on a dark red bar (46) reads as a badge.
"""

# The shades distinct_from tries, nearest first: up to all the way to black or white.
_SHADE_AMOUNTS = tuple(step / 20 for step in range(1, 21))


def parse_color(text: str) -> Color | None:
    """``text`` as the TUI draws it, a CSS name or ``#hex`` in any case, or ``None`` if it names none.

    The one reader of a configured color: the title bar paints
    ``border_color`` with it and the config editor checks the key with it,
    so the editor never accepts a color the app cannot draw.
    """
    try:
        return Color.parse(text.strip().lower())
    except ColorParseError:
        return None


def named_color(name: str, variables: Mapping[str, str]) -> Color:
    """A ``TITLE_BUTTON_COLORS`` or ``CONNECTION_COLORS`` entry as a color, a ``$name`` read from the theme's ``variables``."""
    return Color.parse(variables[name[1:]] if name.startswith("$") else name)


def color_distance(first: Color, second: Color) -> float:
    """How different two colors look: the CIE76 delta E between them in Lab."""
    return math.dist(rgb_to_lab(first), rgb_to_lab(second))


def distinct_from(color: Color, bar: Color) -> Color:
    """``color`` for a button on ``bar``: itself, or its nearest shade that stands apart.

    A button the color of the bar behind it loses its shape (a red
    Disconnected on a red ``border_color``).  The shade moves away from the
    bar's lightness, darker on a bar as light or lighter, lighter on a darker
    one, so it keeps its hue (the state still reads) by the shortest route.
    """
    color_lightness = rgb_to_lab(color).L
    shade = color.darken if color_lightness <= rgb_to_lab(bar).L else color.lighten
    shades = (color, *(shade(amount) for amount in _SHADE_AMOUNTS))
    return next(
        (candidate for candidate in shades if color_distance(candidate, bar) >= BLEND_DISTANCE),
        shades[-1],
    )


def apply_border_color(app: SerialTerminal) -> None:
    """Draw the title bar and the output border in ``border_color``, and the bar's buttons apart from it.

    A color the TUI cannot draw is a config warning and the default, never
    a failed start.  A button the config leaves out (``cfg_enabled``) is
    skipped.
    """
    raw = cfg_value(app.cfg, "border_color") or DEFAULT_BORDER_COLOR
    bar = parse_color(raw)
    if bar is None:
        app._status(
            f"Config warning: invalid border_color: {raw} (drawing {DEFAULT_BORDER_COLOR})",
            "yellow",
        )
        bar = Color.parse(DEFAULT_BORDER_COLOR)
    app.query_one("#title-bar").styles.background = bar
    app.query_one("#output").styles.border = ("solid", bar)
    variables = app.get_css_variables()
    for widget_id, name in TITLE_BUTTON_COLORS.items():
        try:
            _paint(app.query_one(f"#{widget_id}", Button), named_color(name, variables), bar)
        except NoMatches:
            continue
    paint_connection(app)


def paint_connection(app: SerialTerminal) -> None:
    """Draw the port and connection buttons in the color of ``app._conn_state``, apart from the bar."""
    bar = app.query_one("#title-bar").styles.background
    color = named_color(CONNECTION_COLORS[app._conn_state], {})
    for widget_id in ("title-left", "title-right"):
        _paint(app.query_one(f"#{widget_id}", Button), color, bar)


def _paint(button: Button, color: Color, bar: Color) -> None:
    """Draw ``button`` in ``color`` shaded apart from ``bar``; a shaded one gets a label that reads on it."""
    shade = distinct_from(color, bar)
    button.styles.background = shade
    button.styles.color = shade.get_contrast_text() if shade != color else None


def _hotkey_label(btn_id: str) -> str:
    """Return the bracketed hotkey suffix for a title-bar button.

    Local re-export of ``app._hotkey_label`` -- importing it
    directly would create a circular module reference (app imports
    title_bar via lazy stubs).  Resolved on first call instead.
    """
    from termapy.app import _hotkey_label as fn

    return fn(btn_id)


def format_tooltip_value(value: object) -> str:
    """Render a config value for display in a tooltip body line.

    Booleans become ``ON``/``OFF`` (matching how the user toggles
    them in config).  ``None`` becomes ``(none)``.  Strings with
    non-printable characters (like ``\\r``) are wrapped in repr()
    so they're visually distinct from regular text.  Numbers and
    plain strings pass through unchanged.
    """
    if value is None:
        return "(none)"
    if isinstance(value, bool):
        return "ON" if value else "OFF"
    if isinstance(value, str):
        if not value:
            return "(empty)"
        if any(not c.isprintable() for c in value):
            return repr(value)
        return value
    return str(value)


def port_tooltip_pairs(facts: ChipFacts | None) -> list[tuple[str, object]]:
    """Build the kv body for the port-button tooltip from chip facts.

    Pure selection logic (tested in ``tests/test_title_tooltip.py``):
    picks the display fields in a fixed order, drops the ones there is
    nothing to say about, and falls back to a single status line when the
    port wasn't enumerable at all (unplugged cable, nothing listed).  Each
    row is keyed by the label the ``/port.chip`` page uses
    (``CHIP_FIELD_LABELS``) and spelled as that page spells it
    (``chip_fact_text``), so the tooltip reads like that page: ``Serial
    #``, ``VID:PID``, ``USB Speed``, ``up to 3,000,000 baud``.
    """
    from termapy.port_control import CHIP_FIELD_LABELS, chip_fact_text, chip_record

    if facts is None:
        return [("Status", "no USB chip info available")]
    record = chip_record(facts)
    pairs: list[tuple[str, object]] = []
    for field_name in (
        "description",
        "manufacturer",
        "vendor",
        "chip",
        "speed",
        "vid_pid",
        "location",
        "serial_number",
        "negotiated_mbps",
        "driver",
        "latency_timer_ms",
        "max_baud_rate",
        "in_use",
    ):
        spelled = chip_fact_text(field_name, record)
        if spelled is None:
            continue
        pairs.append((CHIP_FIELD_LABELS[field_name], spelled[0]))
    return pairs


def port_identity_pairs(device: str, facts: ChipFacts | None) -> list[tuple[str, object]]:
    """The ``port`` and ``serial #`` rows: the device itself, and its USB serial number when it has one.

    ``device`` is what ``port_control.port_display`` returns, so a config
    that names its port by serial number still shows ``port = COM9`` and
    the number under ``serial #``.  These rows sit among config keys
    (``baud_rate``), so the serial label is the shared one in their
    lower case.
    """
    from termapy.port_control import CHIP_FIELD_LABELS

    pairs: list[tuple[str, object]] = [("port", device or "?")]
    if facts is not None and facts.serial_number:
        pairs.append((CHIP_FIELD_LABELS["serial_number"].lower(), facts.serial_number))
    return pairs


def displayed_port(app: SerialTerminal) -> tuple[str, ChipFacts | None]:
    """The config's port as the device it is now, with that device's facts (registry ``port-display``)."""
    from termapy import port_control

    open_device = app.engine.open_device if app.is_connected else ""
    return port_control.port_display(app.cfg["serial"]["port"], open_device, source=app.port_source)


def format_title_tooltip(title: str, kv_pairs: list[tuple[str, object]], action: str) -> str:
    """Render a title-bar tooltip with the shared three-section layout.

    Pure string formatting (no app, no widgets) -- shared by the config,
    connection-status, and port tooltips, and tested directly in
    ``tests/test_title_tooltip.py``.

    Layout::

        <title>

        key1            = value1
        key2            = value2
        key3            = value3

        Click to: <action>

    Keys are left-aligned and padded so the ``=`` signs line up
    across rows.  Values are formatted with ``format_tooltip_value``
    so booleans appear as ``ON``/``OFF``, ``None`` becomes ``(none)``,
    and strings with control characters are repr'd.

    Args:
        title: Heading line shown at the top.
        kv_pairs: List of (key, value) tuples for the body.  Order
            preserved.  Empty keys are silently skipped.
        action: Verb fragment shown after ``Click to:`` at the bottom.

    Returns:
        Formatted tooltip string with embedded newlines.
    """
    body_pairs = [(k, v) for k, v in kv_pairs if k]
    key_width = max((len(k) for k, _ in body_pairs), default=0)
    lines: list[str] = [title, ""]
    for key, value in body_pairs:
        display = format_tooltip_value(value)
        lines.append(f"{key.ljust(key_width)}  = {display}")
    lines.append("")
    lines.append(f"Click to: {action}")
    return "\n".join(lines)


TITLE_CENTER_MAX = 24
"""The config-title button's width when the title bar has room for it."""

TITLE_CENTER_MIN = 5
"""The narrowest the config-title button gets: an ellipsis and a few letters."""

_TITLE_SPACERS = ("title-spacer-l", "title-spacer-r")


def fit_title_center(app: SerialTerminal) -> None:
    """Size the config-title button to the room the title bar has left.

    The title is the one item that gives way in a narrow window: every
    other button keeps its full label, and the title takes what is left,
    from ``TITLE_CENTER_MAX`` down to ``TITLE_CENTER_MIN`` (its label ends
    in an ellipsis).  A port name like ``usbserial-D20jsv68`` is 14 columns
    wider than ``COM4``, and without this the row ran off the right edge,
    cutting the port button and hiding the connection button.

    Computed here, not with ``fr`` units: Textual sizes ``fr`` from the whole
    row once it is overfull, so the title grew back exactly when it most
    needed to shrink.  Reads the other buttons' laid-out widths, so call it
    after a refresh (``call_after_refresh``) once a label has changed.

    Args:
        app: The SerialTerminal instance.
    """
    try:
        bar = app.query_one("#title-bar")
        center = app.query_one("#title-center", Button)
    except SHUTDOWN_RACE:
        return
    used = 0
    for widget in bar.children:
        if widget is center or widget.id in _TITLE_SPACERS or not widget.display:
            continue
        margin = widget.styles.margin
        used += widget.outer_size.width + margin.left + margin.right
    center_margin = center.styles.margin
    room = bar.size.width - used - center_margin.left - center_margin.right - len(_TITLE_SPACERS)
    width = max(TITLE_CENTER_MIN, min(TITLE_CENTER_MAX, room))
    if center.styles.width is None or center.styles.width.value != width:
        center.styles.width = width


class TitleBar(Horizontal):
    """The title-bar row: refits its config title whenever its own width changes.

    Its own ``Resize`` is the signal, not the app's: Textual debounces a
    terminal resize and hands it to the screen, so the app hears of it
    before the bar has its new width.
    """

    def on_resize(self) -> None:
        """Refit the config title to the bar's new width."""
        self.call_after_refresh(fit_title_center, self.app)


def update_title(app: SerialTerminal, display: tuple[str, ChipFacts | None] | None = None) -> None:
    """Refresh all three title-bar buttons with the current cfg/connection state.

    Called from lifecycle hooks (on_mount, _on_connected,
    _on_config_result), config switches, and a hover on a title button.
    Recomputes the center button label (cfg title), the cfg-button
    tooltip (kv summary), and delegates port-button refresh to
    ``update_conn_tooltip``.

    During teardown or before initial mount the title-bar widgets
    aren't available; bails quietly instead of raising NoMatches into
    the caller.

    Args:
        app: The SerialTerminal instance.
        display: ``(device, facts)`` already looked up off the main thread
            (the hover refresh); None looks them up here.
    """
    # Called from lifecycle hooks (on_mount, _on_connected,
    # _on_config_result) and config switches.  During teardown or
    # before initial mount the title-bar widgets aren't available;
    # bail quietly instead of raising NoMatches into the caller.
    if app._shutting_down:
        return
    try:
        center = app.query_one("#title-center", Button)
    except SHUTDOWN_RACE:
        return
    title = cfg_value(app.cfg, "title") or app.config_path
    center.label = Text(title)

    # Cfg button (center) tooltip
    cfg_title = cfg_value(app.cfg, "title") or (
        Path(app.config_path).stem if app.config_path else "Config"
    )
    serial = app.cfg["serial"]
    sb = serial["stop_bits"]
    sb_str = str(int(sb)) if sb == int(sb) else str(sb)
    frame = f"{serial['byte_size']}{serial['parity']}{sb_str}"
    # Resolved once for all three tooltips: the device, not the config's spec.
    device, facts = display if display is not None else displayed_port(app)
    cfg_pairs: list[tuple[str, object]] = [
        ("config_path", app.config_path or "(none)"),
        *port_identity_pairs(device, facts),
        ("baud_rate", serial["baud_rate"]),
        ("frame", frame),
        ("flow_control", serial["flow_control"]),
        ("encoding", cfg_value(app.cfg, "encoding")),
        ("eol", cfg_value(app.cfg, "eol")),
        ("on_connect_cmd", cfg_value(app.cfg, "on_connect_cmd") or None),
        ("auto_connect", bool(cfg_value(app.cfg, "auto_connect"))),
        ("auto_reconnect", bool(cfg_value(app.cfg, "auto_reconnect"))),
        # Live echo flags (what /term.echo and /term.echo_repl toggle), so
        # the tooltip reflects current state and moves with the toggles.
        # echo = device-command echo (flag seeded from cfg); echo_repl
        # = REPL/slash-command echo (session-only, no cfg key).
        ("echo", bool(app.repl.echo)),
        ("echo_repl", bool(app.repl.echo_repl)),
        ("timestamps", bool(cfg_value(app.cfg, "timestamps"))),
    ]
    # The tooltips are text (paths, ports, on_connect_cmd), so Text: Textual
    # would read a str as markup (registry widget-text-literal).
    center.tooltip = Text(
        format_title_tooltip(cfg_title, cfg_pairs, f"edit config ({_hotkey_label('title-center')})")
    )

    # Port button (left) tooltip + label: titled by the device, its chip
    # facts below (the serial number among them).
    try:
        port_btn = app.query_one("#title-left", Button)
        port_btn.label = Text(app._port_info_str(device))
        # A Button's label repaints but does not re-measure: without this the
        # button keeps its first label's width.  Found 2026-11-23 on macOS:
        # opened as a short name, connected as usbserial-D20jsv68, it read
        # usbserial-D2 with the baud cut off.
        port_btn.refresh(layout=True)
        port_btn.tooltip = Text(
            format_title_tooltip(
                device or "(none)", port_tooltip_pairs(facts), "select serial port"
            )
        )
    except SHUTDOWN_RACE:
        pass

    # Connection status button (right) tooltip
    app._update_conn_tooltip(display=(device, facts))
    # The port label may have changed width: refit the title once it is laid out.
    app.call_after_refresh(fit_title_center, app)


def update_conn_tooltip(
    app: SerialTerminal,
    widget: Button | None = None,
    display: tuple[str, ChipFacts | None] | None = None,
) -> None:
    """Update the connection button tooltip with status and config.

    Uses the shared three-section layout (title / kv body / action).
    Title is the live connection state (Connected / Disconnected).
    Body shows the device and its serial number, and the auto-connect /
    auto-reconnect flags as ON/OFF so the user can discover them without
    opening config.  Action verb tracks state: "disconnect" when
    connected, "connect" when not.

    Args:
        app: The SerialTerminal instance.
        widget: The connection button, when the caller has it.
        display: ``(device, facts)`` already resolved by the caller
            (``update_title``), so one refresh resolves the port once.
    """
    try:
        if widget is None:
            widget = app.query_one("#title-right", Button)
        connected = app.is_connected
        title = "Connected" if connected else DISCONNECTED
        action = "disconnect" if connected else "connect"
        device, facts = display if display is not None else displayed_port(app)
        pairs: list[tuple[str, object]] = [
            *port_identity_pairs(device, facts),
            ("auto_connect", bool(cfg_value(app.cfg, "auto_connect"))),
            ("auto_reconnect", bool(cfg_value(app.cfg, "auto_reconnect"))),
        ]
        widget.tooltip = Text(format_title_tooltip(title, pairs, action))
    except SHUTDOWN_RACE:
        pass  # title widgets unmounted during teardown / reload


def update_port(app: SerialTerminal, port: str) -> None:
    """Change the serial port for this session and reconnect.

    With no config loaded the pick runs ``/port.connect <port>``, which
    opens the port's scratch config.  In a scratch session the port is the
    config's name, so another port is
    another config: the pick opens that port's own scratch config, made on the
    spot if it is new, with ``/cfg.load`` (which asks about unsaved settings
    first).  In a project config the port is a
    session change, kept or dropped like any other, and ``$(env.NAME)``
    templates in the file stay intact (registry ``scratch-config-port-is-name``).
    """
    import copy

    from termapy.config import is_scratch_config, scratch_config

    if not app.config_path:
        # With no config the pick is /port.connect's: it opens the port's
        # scratch config (decision 2026-12-09), one rule in every frontend.
        app._dispatch_on_thread(app._repl_line(f"port.connect {port}"))
        return
    if is_scratch_config(app.config_path):
        try:
            path, _ = scratch_config(port, "")
        except (OSError, ValueError, RuntimeError) as e:
            app._status(f"Cannot open {port}: {e}", "red")
            return
        app._dispatch_on_thread(app._repl_line(f"cfg.load {path}"))
        return
    # app.cfg is a read-only MappingProxyType view (ReplEngine owns the dict).
    # dict() un-proxies the top level so deepcopy can build a fully mutable
    # copy; deepcopy chokes on a mappingproxy ("cannot pickle 'mappingproxy'").
    cfg = copy.deepcopy(dict(app.cfg))
    cfg["serial"]["port"] = port
    app._switch_config(cfg, app.config_path, keep_connection=True, keep_session=True)
    if app.is_connected:
        app._status(f"Port changed to {port} (session)", "green")
