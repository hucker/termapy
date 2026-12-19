"""Interactive protocol debug screen.

Loads a TOML .pro script and presents test cases in a checkbox list.
Check tests to include them in a run, click Run to execute all checked
tests and see actual responses with per-byte color-coded comparison.
"""

from __future__ import annotations

import threading
import time
from datetime import datetime
from io import TextIOWrapper
from pathlib import Path
from typing import TYPE_CHECKING, cast

from rich.text import Text
from textual import on, work
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.validation import ValidationResult, Validator
from textual.widgets import (
    Button,
    Input,
    RichLog,
    Rule,
    SelectionList,
    Static,
)

from termapy import diag_log
from termapy.defaults import cfg_value
from termapy.dialogs._common import box_css
from termapy.folders import PROTO, PROTO_RESULTS, data_folder, ensure_folder, read_script_text
from termapy.plugins import REQUIREMENT_HINTS, BoundaryException
from termapy.protocol import (
    DIFF_STYLES,
    ProtoScript,
    TestCase,
    VisualizerInfo,
    apply_format,
    build_results,
    build_test_result,
    diff_columns as proto_diff_columns,
    extract_fmt_title,
    match_response,
    parse_format_spec,
    result_path,
    strip_ansi,
    write_results,
)
from termapy.scripting import format_duration
from termapy.serial_port import format_hex
from termapy.widgets import SelectableRichLog, StrongSelectionList

if TYPE_CHECKING:
    from termapy.plugins import PluginContext

_JSON_FIELD_TIP = (
    "Where results are written when the JSON option is on: a name inside proto/test/, "
    "subfolders allowed. "
    "{name} is the config, {proto_name} the script, and {datetime}, {date} and {time} "
    "the time of the run."
)


class _ResultsName(Validator):
    """The JSON file field's check: the rule the write applies, asked as the user types."""

    def __init__(self, proto_name: str, config_name: str) -> None:
        """Remember what the placeholders expand to.

        Args:
            proto_name: The ``.pro`` file's stem.
            config_name: The config's name.
        """
        super().__init__()
        self._proto_name = proto_name
        self._config_name = config_name

    def validate(self, value: str) -> ValidationResult:
        """Fail with the reason the write would give, so the field and the run agree."""
        try:
            result_path(Path(), value.strip(), self._proto_name, self._config_name)
        except ValueError as e:
            return self.failure(str(e))
        return self.success()


# Shared button CSS matching dialogs.py pattern
_BTN_CSS = """
    min-width: 0; width: auto; height: 1; min-height: 1;
    border: none; margin: 0 0 0 1;
"""

# The run options, as (key, label, what it does).  One table: the column
# is built from it, every accessor reads a key out of it, and the help is
# the row's own tooltip -- so an option is added in one place rather than
# as a widget, an id, a getter and a sentence somewhere else.
OPTIONS: tuple[tuple[str, str, str], ...] = (
    (
        "stop_on_error",
        "Stop on Error",
        "End the run at the first failing test instead of working through the rest.",
    ),
    (
        "show_viz",
        "Show viz string",
        "Print the raw format spec above each table, to see how a visualizer read the bytes.",
    ),
    ("compact", "Compact", "Fewer blank lines per test, for a long run."),
    ("json", "JSON", "Also write the results to the JSON file named below."),
)

# What Run says when nothing is checked.  Named because it is also the
# message that clears itself: once a test is checked the complaint is
# answered, and leaving it on screen reads as a failure that is still
# current (Chuck 2026-10-28).
_PICK_A_TEST = "Please select at least one test"


class ProtoDebugScreen(ModalScreen[None]):
    """Interactive protocol debug screen for TOML .pro scripts."""

    BINDINGS = [
        ("ctrl+q", "dismiss_modal", "Close"),
        ("escape", "dismiss_modal", "Close"),
    ]

    def action_dismiss_modal(self) -> None:
        """Close the modal on Ctrl+Q or Escape."""
        self.dismiss(None)

    CSS = f"""
    ProtoDebugScreen {{ align: center middle; }}
    ProtoDebugScreen Button {{ {_BTN_CSS} }}
    ProtoDebugScreen Input {{
        width: 4; margin: 0;
        background: $primary-background;
    }}
    ProtoDebugScreen .input-label {{
        width: 12; height: 1; margin: 0;
        color: $text-muted; text-align: right;
    }}
    ProtoDebugScreen Rule {{
        height: 1;
        margin: 0;
        color: $primary-darken-2;
    }}

    #proto-debug-dialog {{
        width: 96%;
        height: 90%;
        border: thick $primary;
        background: $surface;
        padding: 0 2 1 2;
    }}
    #proto-debug-title {{
        height: 1;
        text-style: bold;
    }}
    #proto-debug-top {{
        height: auto;
        margin: 1 0 0 0;
        /* Four columns of fixed width: on a narrow terminal the last of
           them would simply be cut off, so the row scrolls sideways and
           every control stays reachable. */
        overflow-x: auto;
    }}
    #test-col {{
        width: 50; height: auto;
    }}
    #test-label {{
        width: auto; height: 1; margin: 0;
        color: $text-muted;
    }}
    #proto-debug-select {{
        width: 48;
        height: auto;
        max-height: 8;
    }}
    {box_css("#proto-debug-select", "tall")}
    #viz-label, #opt-label {{
        width: auto; height: 1; margin: 0;
        color: $text-muted;
    }}
    #sel-opts {{
        width: 23; height: auto; max-height: 6;
        margin: 0;
    }}
    {box_css("#sel-opts", "tall")}
    #sel-viz {{
        width: 28; height: auto; max-height: 5;
        margin: 0;
    }}
    {box_css("#sel-viz", "tall")}
    #viz-col {{
        width: 29; height: auto; margin: 0 0 0 1;
    }}
    #chk-col {{
        width: 23; height: auto; margin: 0 0 0 1;
    }}
    #input-col {{
        width: auto; height: 1; margin: 1 0 0 1;
    }}
    .input-row {{
        height: 1; width: auto;
    }}
    #input-json-file {{
        width: 34; margin: 0;
        background: $primary-background;
    }}
    #input-json-file.-invalid {{
        background: $error 50%;
    }}
    #proto-debug-detail {{
        height: 1fr;
    }}
    #proto-debug-status {{
        height: 1;
    }}
    #proto-debug-buttons {{
        height: 1;
    }}
    """

    def __init__(
        self, path: Path, ctx: PluginContext, script: ProtoScript, visualizers: list[VisualizerInfo]
    ) -> None:
        """Initialize the debug screen.

        Args:
            path: Path to the .pro script file.
            ctx: Plugin context for serial I/O.
            script: Parsed TOML proto script.
            visualizers: Available packet visualizers.
        """
        super().__init__()
        self._path = path
        self._ctx = ctx
        self._script = script
        self._run_active = False
        # True while _PICK_A_TEST is the status line, so checking a test
        # can take it back down without wiping a run summary.
        self._asked_for_a_test = False
        # True while the status line says the JSON file name is invalid, so a
        # fixed name can take it back down without wiping a run summary.
        self._json_warned = False
        # Set by the Stop button; the run worker checks it between tests
        # and waits on it through the between-run delay.
        self._stop_requested = threading.Event()
        self._log_file: TextIOWrapper | None = None
        # Filter visualizers: if script specifies viz list, keep only those
        # plus Hex and Text (always available)
        if script.viz:
            allowed = {n.lower() for n in script.viz} | {"hex", "text"}
            self._visualizers = [
                visualizer for visualizer in visualizers if visualizer.name.lower() in allowed
            ]
        else:
            self._visualizers = visualizers
        self._results: dict[int, tuple[bytes | None, float, bool | None]] = {}

    def compose(self) -> ComposeResult:
        """Build the debug screen layout."""
        script = self._script
        title = script.name or self._path.name

        with Vertical(id="proto-debug-dialog"):
            yield Static(f"Protocol Debug: {title}", id="proto-debug-title", markup=False)
            with Horizontal(id="proto-debug-top"):
                with Vertical(id="test-col"):
                    yield Static("Tests", id="test-label")
                    sl = StrongSelectionList[int](id="proto-debug-select")
                    for test in script.tests:
                        label = f"{test.name} [{test.viz}]" if test.viz else test.name
                        sl.add_option((label, test.index, True))
                    # A long test name is cut off by the column, and what
                    # a test SENDS is the thing you want to check before
                    # running it; the row carries both.
                    sl.set_option_tooltips(
                        {
                            test.index: f"{test.name}\nSends: {test.send_raw}"
                            if test.send_raw
                            else test.name
                            for test in script.tests
                        }
                    )
                    yield sl
                with Vertical(id="viz-col"):
                    viz_label = Static("Visualizations", id="viz-label")
                    viz_label.tooltip = "Visualizer selection"
                    yield viz_label
                    # Sort: custom visualizers first, then Hex/Text last
                    always_last = {"hex", "text"}
                    ordered = [
                        visualizer
                        for visualizer in self._visualizers
                        if visualizer.name.lower() not in always_last
                    ] + [
                        visualizer
                        for visualizer in self._visualizers
                        if visualizer.name.lower() in always_last
                    ]
                    viz_sl = StrongSelectionList[int](id="sel-viz")
                    for viz in ordered:
                        idx = self._visualizers.index(viz)
                        viz_sl.add_option((viz.name, idx, idx == 0))
                    # VisualizerInfo.description is documented as "tooltip
                    # text describing the visualizer" and the built-ins
                    # have written one since they were added; nothing had
                    # ever shown it.
                    viz_sl.set_option_tooltips(
                        {
                            self._visualizers.index(viz): viz.description
                            for viz in ordered
                            if viz.description
                        }
                    )
                    yield viz_sl
                with Vertical(id="chk-col"):
                    yield Static("Options", id="opt-label")
                    # The same widget as Tests and Visualizations, not four
                    # standalone checkboxes: a bordered row reads as something
                    # you click, and one interaction model serves all three
                    # columns.  Unlike the other two there is no at-least-one
                    # rule -- these are independent, and all-off is the
                    # default the screen opens with.
                    opt_sl = StrongSelectionList[str](id="sel-opts")
                    for key, label, _tip in OPTIONS:
                        opt_sl.add_option((label, key, False))
                    opt_sl.set_option_tooltips({key: tip for key, _, tip in OPTIONS})
                    yield opt_sl
            # Its own row under the three lists: bordered lists are wider
            # than the plain-text checkboxes they replaced, and four
            # columns no longer fit an 80- or 116-wide terminal -- the
            # settings were simply cut off.  Reading "what to run" above
            # "how to run it" is the better grouping anyway.
            with Horizontal(id="input-col"):
                yield Static("Repeat:", classes="input-label")
                yield Input(value="1", id="input-repeat", type="integer", compact=True)
                yield Static("Delay (ms):", classes="input-label")
                yield Input(value="10", id="input-delay", type="integer", compact=True)
                yield Static("JSON file:", classes="input-label")
                json_default = self._script.json_file or cfg_value(
                    self._ctx.cfg, "proto_results_template"
                )
                config_name = Path(self._ctx.config_path).stem if self._ctx.config_path else ""
                json_input = Input(
                    value=json_default,
                    id="input-json-file",
                    compact=True,
                    validators=[_ResultsName(self._path.stem, config_name)],
                )
                json_input.tooltip = Text(_JSON_FIELD_TIP)
                yield json_input
            yield Rule()
            # Selectable, so a run's results can be dragged over and copied (Ctrl+C).
            yield SelectableRichLog(id="proto-debug-detail", wrap=False)
            yield Static("", id="proto-debug-status")
            yield Rule()
            with Horizontal(id="proto-debug-buttons"):
                setup_btn = Button(
                    "Setup", id="btn-dbg-setup", variant="primary", disabled=not script.setup
                )
                setup_btn.tooltip = (
                    "Run setup commands" if script.setup else "No setup commands in script"
                )
                yield setup_btn
                yield Button("Run", id="btn-dbg-send", variant="success")
                stop_btn = Button("Stop", id="btn-dbg-stop", variant="error", disabled=True)
                stop_btn.tooltip = "Stop after the current test"
                yield stop_btn
                td_btn = Button(
                    "Teardown",
                    id="btn-dbg-teardown",
                    variant="warning",
                    disabled=not script.teardown,
                )
                td_btn.tooltip = (
                    "Run teardown commands" if script.teardown else "No teardown commands in script"
                )
                yield td_btn
                # The log opens in the system viewer, which needs a desktop
                # the user sees: disabled, saying so, in a session without
                # one (SSH without X11, a --web tab).
                gui_apps = self._ctx.capabilities.gui_apps
                log_btn = Button("Log", id="btn-dbg-log", disabled=not gui_apps)
                log_btn.tooltip = (
                    "Open the debug log in the system viewer."
                    if gui_apps
                    else f"Needs {REQUIREMENT_HINTS['gui_apps']}."
                )
                log_btn.styles.background = "dodgerblue"
                yield log_btn
                help_btn = Button("Help", id="btn-dbg-help")
                help_btn.tooltip = "What this screen's lists, options and fields do."
                yield help_btn
                yield Button("Close", id="btn-dbg-close", variant="error")

    def _get_checked_tests(self) -> list[TestCase]:
        """Get all test cases whose checkboxes are checked.

        Returns:
            List of checked TestCase objects in script order.
        """
        sl = self.query_one("#proto-debug-select", SelectionList)
        checked_indices = set(sl.selected)
        return [test for test in self._script.tests if test.index in checked_indices]

    def _get_highlighted_test(self) -> TestCase | None:
        """Get the test case at the current cursor position.

        Returns:
            The highlighted TestCase, or None.
        """
        sl = self.query_one("#proto-debug-select", SelectionList)
        if sl.highlighted is not None:
            option = sl.get_option_at_index(sl.highlighted)
            idx = option.value
            for test in self._script.tests:
                if test.index == idx:
                    return test
        return None

    @on(SelectionList.SelectedChanged, "#proto-debug-select")
    def _on_tests_changed(self, event: SelectionList.SelectedChanged) -> None:
        """Take down "select at least one test" once a test is checked.

        A refusal that stays on screen after it has been answered reads
        as a failure that is still current.  Only that message is
        cleared, never a run summary (Chuck 2026-10-28).
        """
        if self._asked_for_a_test and self._get_checked_tests():
            self._asked_for_a_test = False
            self._set_status("")

    @on(SelectionList.SelectionHighlighted, "#proto-debug-select")
    def _on_test_highlighted(self, event: SelectionList.SelectionHighlighted) -> None:
        """Update detail panel when cursor moves to a test.

        Suppressed while tests are running to preserve the scrolling log.
        """
        if self._run_active:
            return
        tc = self._get_highlighted_test()
        if tc is None:
            self._clear_detail()
            return
        self._show_test_detail(tc)

    @on(SelectionList.SelectedChanged, "#sel-viz")
    def _on_viz_changed(self, event: SelectionList.SelectedChanged) -> None:
        """Refresh detail panel when visualizer selection changes.

        Enforces at least one visualizer checked.
        """
        viz_sl = self.query_one("#sel-viz", SelectionList)
        if not viz_sl.selected:
            # Re-check the first option if nothing is selected.  By the
            # option's OWN value: the options are added with their index
            # into self._visualizers, while sort_order is the display
            # order the rows were sorted by (hex is 10, text 20), so
            # selecting a sort_order put a value in the selection that no
            # option has -- the list stayed empty and the guard did
            # nothing (found 2026-10-28, from a screenshot of an empty
            # Visualizations list).
            if viz_sl.option_count:
                viz_sl.select(viz_sl.get_option_at_index(0).value)
            return
        tc = self._get_highlighted_test()
        if tc is not None:
            self._show_test_detail(tc)

    def _get_active_visualizers(
        self,
        tc: TestCase | None = None,
    ) -> list[VisualizerInfo]:
        """Return visualizers whose checkboxes are checked.

        Also includes any forced per-test visualizer.

        Args:
            tc: Current test case (for per-test forced viz).

        Returns:
            List of active VisualizerInfo instances (deduplicated).
        """
        viz_sl = self.query_one("#sel-viz", SelectionList)
        checked = set(viz_sl.selected)
        active = [v for i, v in enumerate(self._visualizers) if i in checked]

        # Add forced per-test visualizer if not already checked
        if tc and tc.viz:
            active_names = {v.name.lower() for v in active}
            if tc.viz.lower() not in active_names:
                for visualizer in self._visualizers:
                    if visualizer.name.lower() == tc.viz.lower():
                        active.append(visualizer)
                        break

        return active

    def _render_test_detail(self, tc: TestCase) -> Text:
        """Build Rich Text for a test case's detail view.

        Args:
            tc: The test case to render.

        Returns:
            Combined Rich Text with tables, viz strings, and result.
        """
        lines: list[Text | str] = []
        lines.append(Text(tc.name, style="bold"))
        if tc.setup:
            lines.append(Text(f"  setup: {', '.join(tc.setup)}", style="dim"))
        if tc.teardown:
            lines.append(Text(f"  teardown: {', '.join(tc.teardown)}", style="dim"))

        # Get result data if available
        actual_data: bytes | None = None
        elapsed_ms = 0.0
        passed: bool | None = None
        if tc.index in self._results:
            actual_data, elapsed_ms, passed = self._results[tc.index]

        # Show format spec strings above tables when checkbox is checked
        active_vizs = self._get_active_visualizers(tc)
        if self._get_show_viz():
            for active_viz in active_vizs:
                tx_spec = active_viz.format_spec(tc.send_data)
                if tx_spec:
                    lines.append(Text(f"  [{active_viz.name}] TX: {tx_spec}", style="cyan"))
                rx_spec = active_viz.format_spec(tc.expect_data)
                if rx_spec and rx_spec != tx_spec:
                    lines.append(Text(f"  [{active_viz.name}] RX: {rx_spec}", style="cyan"))
            lines.append("")

        # Render inline format tables (always on when present)
        compact = self._get_compact()
        if tc.send_fmt:
            title, spec = extract_fmt_title(tc.send_fmt)
            cols = parse_format_spec(spec)
            headers, values = apply_format(tc.send_data, cols)
            self._render_unified_table(
                lines,
                title or "Custom TX",
                headers,
                [("TX", values, "bold cyan", [])],
                [],
                [],
                [],
                has_actual=False,
                is_timeout=False,
            )
            if not compact:
                lines.append("")
        if tc.expect_fmt:
            title, spec = extract_fmt_title(tc.expect_fmt)
            cols = parse_format_spec(spec)
            _, exp_values = apply_format(tc.expect_data, cols)
            act_values: list[str] = []
            act_statuses: list[str] = []
            if actual_data is not None:
                _, _, act_values, act_statuses = proto_diff_columns(
                    actual_data, tc.expect_data, tc.expect_mask, cols
                )
            self._render_unified_table(
                lines,
                title or "Custom RX",
                [c.name for c in cols if c.type_code != "_"],
                [],
                exp_values,
                act_values,
                act_statuses,
                has_actual=(actual_data is not None),
                is_timeout=(tc.index in self._results and actual_data is None),
            )
            if not compact:
                lines.append("")

        # Render tables: TX then RX for each visualizer
        for active_viz in active_vizs:
            self._build_tx_table(lines, tc, active_viz)
            if not compact:
                lines.append("")
            self._build_rx_table(lines, tc, active_viz, actual_data)
            if not compact:
                lines.append("")

        # Result line (once, after all tables)
        if tc.index in self._results:
            if passed:
                # passed=True is only stored alongside non-None response
                # data (see _run_test_case:915).  Asserting makes the
                # cross-variable invariant explicit for the type checker
                # and gives a clear error if the invariant ever breaks.
                assert actual_data is not None, "passed implies response data"
                lines.append(
                    Text(
                        f"  PASS ({len(actual_data)} bytes, {format_duration(elapsed_ms / 1000)})",
                        style="bold italic bright_green",
                    )
                )
            else:
                lines.append(Text("  FAIL", style="bold italic red"))

        combined = Text()
        for line in lines:
            if isinstance(line, str):
                combined.append(line)
            else:
                combined.append_text(line)
            combined.append("\n")
        return combined

    def _show_test_detail(self, tc: TestCase) -> None:
        """Show a single test's detail (interactive click mode).

        Clears the log and writes the test detail.

        Args:
            tc: The test case to display.
        """
        log = self.query_one("#proto-debug-detail", RichLog)
        log.clear()
        log.write(self._render_test_detail(tc))

    def _append_test_detail(self, tc: TestCase) -> None:
        """Append a test's detail to the scrolling log (run mode).

        Adds the test detail without clearing.

        Args:
            tc: The test case to append.
        """
        log = self.query_one("#proto-debug-detail", RichLog)
        log.write(self._render_test_detail(tc))

    def _clear_detail(self) -> None:
        """Clear the detail log panel."""
        self.query_one("#proto-debug-detail", RichLog).clear()

    def _build_tx_table(
        self,
        lines: list[Text | str],
        tc: TestCase,
        viz: VisualizerInfo,
    ) -> None:
        """Build the TX portion of a visualizer table.

        Args:
            lines: List to append table lines to.
            tc: Test case.
            viz: Visualizer to use for formatting.
        """
        tx_headers, tx_values = viz.format_columns(tc.send_data)
        self._render_unified_table(
            lines,
            f"{viz.name} TX",
            tx_headers,
            [("TX", tx_values, "bold cyan", [])],
            [],
            [],
            [],
            has_actual=False,
            is_timeout=False,
        )

    def _build_rx_table(
        self,
        lines: list[Text | str],
        tc: TestCase,
        viz: VisualizerInfo,
        actual_data: bytes | None,
    ) -> None:
        """Build the RX (Expected+Actual) portion of a visualizer table.

        Args:
            lines: List to append table lines to.
            tc: Test case.
            viz: Visualizer to use for formatting.
            actual_data: Actual received bytes, or None.
        """
        exp_headers, exp_values = viz.format_columns(tc.expect_data)

        act_values: list[str] = []
        act_statuses: list[str] = []
        if actual_data is not None:
            _, _, act_values, act_statuses = viz.diff_columns(
                actual_data, tc.expect_data, tc.expect_mask
            )

        self._render_unified_table(
            lines,
            f"{viz.name} RX",
            exp_headers,
            [],
            exp_values,
            act_values,
            act_statuses,
            has_actual=(actual_data is not None),
            is_timeout=(tc.index in self._results and actual_data is None),
        )

    def _render_unified_table(
        self,
        lines: list[Text | str],
        title: str,
        headers: list[str],
        extra_rows: list[tuple[str, list[str], str, list[str]]],
        exp_values: list[str],
        act_values: list[str],
        act_statuses: list[str],
        has_actual: bool,
        is_timeout: bool,
    ) -> None:
        """Render a bordered multi-column table.

        Args:
            lines: List to append table lines to.
            title: Table title (visualizer name).
            headers: Column headers.
            extra_rows: Additional rows as (label, values, style, statuses).
            exp_values: Expected row values (empty to skip).
            act_values: Actual row values (empty to skip).
            act_statuses: Per-column status for actual row.
            has_actual: Whether actual data exists.
            is_timeout: Whether this is a timeout result.
        """
        label_w = max(10, len(title))
        n_cols = len(headers)
        if n_cols == 0:
            return

        # Calculate column widths: max of header, all row values.
        # For "mixed" status, values contain Rich markup - measure visible
        # cell length instead of raw string length.
        def _visible_len(val: str, status: str) -> int:
            if status == "mixed":
                return Text.from_markup(val).cell_len
            return len(val)

        col_widths = [len(header) for header in headers]
        for _, values, _, row_statuses in extra_rows:
            for i, v in enumerate(values):
                if i < n_cols:
                    st = row_statuses[i] if i < len(row_statuses) else ""
                    col_widths[i] = max(col_widths[i], _visible_len(v, st))
        for i, v in enumerate(exp_values):
            if i < n_cols:
                col_widths[i] = max(col_widths[i], len(v))
        for i, v in enumerate(act_values):
            if i < n_cols:
                st = act_statuses[i] if i < len(act_statuses) else ""
                col_widths[i] = max(col_widths[i], _visible_len(v, st))

        # Build border strings
        def border_line(left: str, mid: str, sep: str, right: str) -> str:
            parts = [left, "─" * (label_w + 2)]
            for col_width in col_widths:
                parts.append(sep)
                parts.append("─" * (col_width + 2))
            parts.append(right)
            return "".join(parts)

        # Top border
        lines.append(Text("  " + border_line("┌", "─", "┬", "┐"), style="dim"))

        # Header row
        hdr = Text("  │ ", style="dim")
        hdr.append(title.ljust(label_w), style="bold")
        for i, header in enumerate(headers):
            hdr.append(Text(" │ ", style="dim"))
            hdr.append(header.center(col_widths[i]), style="bold")
        hdr.append(Text(" │", style="dim"))
        lines.append(hdr)

        # Header separator
        lines.append(Text("  " + border_line("├", "─", "┼", "┤"), style="dim"))

        # Extra rows (TX)
        for label, values, style, _ in extra_rows:
            row = Text("  │ ", style="dim")
            row.append(label.ljust(label_w), style="bold")
            for i in range(n_cols):
                row.append(Text(" │ ", style="dim"))
                val = values[i] if i < len(values) else ""
                row.append(val.ljust(col_widths[i]), style=style)
            row.append(Text(" │", style="dim"))
            lines.append(row)

        # Expected row
        if exp_values:
            row = Text("  │ ", style="dim")
            row.append("Expected".ljust(label_w), style="bold")
            for i in range(n_cols):
                row.append(Text(" │ ", style="dim"))
                val = exp_values[i] if i < len(exp_values) else ""
                row.append(val.ljust(col_widths[i]), style="dim")
            row.append(Text(" │", style="dim"))
            lines.append(row)

        # Actual row with per-column coloring
        if has_actual and act_values:
            row = Text("  │ ", style="dim")
            row.append("Actual".ljust(label_w), style="bold")
            for i in range(n_cols):
                row.append(Text(" │ ", style="dim"))
                val = act_values[i] if i < len(act_values) else ""
                status = act_statuses[i] if i < len(act_statuses) else "match"
                if status == "mixed":
                    # Per-byte markup - parse and pad to column width
                    styled = Text.from_markup(val)
                    pad = col_widths[i] - styled.cell_len
                    if pad > 0:
                        styled.append(" " * pad)
                    row.append_text(styled)
                else:
                    style = DIFF_STYLES.get(status, "")
                    row.append(val.ljust(col_widths[i]), style=style)
            row.append(Text(" │", style="dim"))
            lines.append(row)
        elif is_timeout:
            row = Text("  │ ", style="dim")
            row.append("Actual".ljust(label_w), style="bold")
            for i in range(n_cols):
                row.append(Text(" │ ", style="dim"))
                row.append("---".ljust(col_widths[i]), style="bold red")
            row.append(Text(" │", style="dim"))
            lines.append(row)

        # Bottom border
        lines.append(Text("  " + border_line("└", "─", "┴", "┘"), style="dim"))

    def _field_int(self, selector: str, what: str, low: int, default: int) -> int:
        """One number field, read the way the rest of termapy reads user text.

        A blank field means the default it opened with.  Anything else
        must be a whole number at or above ``low``; text that is not, or
        a number below it, raises rather than being quietly swapped for
        something else.  Both fields used to swallow every failure --
        ``abc`` ran once, ``-5`` ran once, and a deliberate ``0`` repeat
        was rewritten to 1 -- which is the silent default on garbage the
        project rules forbid (found 2026-10-28, beside three other
        quiet substitutions on this screen).

        Raises:
            ValueError: the text is not a number, or is below ``low``.
        """
        text = self.query_one(selector, Input).value.strip()
        if not text:
            return default
        try:
            value = int(text)
        except ValueError:
            raise ValueError(f"Invalid {what}: {text}") from None
        if value < low:
            raise ValueError(f"Invalid {what}: {text} (minimum {low})")
        return value

    def _get_repeat_count(self) -> int:
        """How many times to run the checked tests; blank means once.

        Raises:
            ValueError: the field does not hold a whole number of 1 or more.
        """
        return self._field_int("#input-repeat", "repeat count", 1, 1)

    def _get_start_delay(self) -> float:
        """The between-test delay in seconds; blank means none.

        Raises:
            ValueError: the field does not hold a whole number of 0 or more.
        """
        return self._field_int("#input-delay", "delay", 0, 0) / 1000.0

    def _option(self, key: str) -> bool:
        """Whether the run option ``key`` (a key of ``OPTIONS``) is checked."""
        return key in set(self.query_one("#sel-opts", SelectionList).selected)

    def _get_stop_on_error(self) -> bool:
        """Get the stop-on-error option state."""
        return self._option("stop_on_error")

    def _get_show_viz(self) -> bool:
        """Get the Show Viz option state."""
        return self._option("show_viz")

    def _get_compact(self) -> bool:
        """Get the Compact option state."""
        return self._option("compact")

    def _get_json_enabled(self) -> bool:
        """Get the JSON option state."""
        return self._option("json")

    def _highlight_test(self, tc: TestCase) -> None:
        """Move the SelectionList cursor to a specific test case.

        Args:
            tc: Test case to highlight.
        """
        sl = self.query_one("#proto-debug-select", SelectionList)
        for i, script_tc in enumerate(self._script.tests):
            if script_tc.index == tc.index:
                sl.highlighted = i
                break

    @on(Button.Pressed, "#btn-dbg-send")
    def _on_send(self) -> None:
        """Run the checked tests, or say what is missing.

        Running with nothing checked used to fall back to the highlighted
        row, which looked like the screen ignoring the checkboxes: one
        test ran out of six unchecked ones with nothing said.  It asks
        now (Chuck 2026-10-28).
        """
        if self._run_active:
            self._set_status("Already running", "bold yellow")
            return
        tests = self._get_checked_tests()
        if not tests:
            self._set_status(_PICK_A_TEST, "bold red")
            self._asked_for_a_test = True
            return
        # Read the number fields HERE, before the worker starts: on the
        # worker a bad one would raise inside a thread, and the point of
        # refusing is to say so on the status line.
        try:
            self._get_repeat_count()
            self._get_start_delay()
        except ValueError as e:
            self._set_status(str(e), "bold red")
            return
        self._stop_requested.clear()
        self._set_run_state(True)
        self._run_tests(tests)

    @on(Button.Pressed, "#btn-dbg-stop")
    def _on_stop(self) -> None:
        """Ask the run worker to stop after the current test."""
        self._stop_requested.set()
        self._set_status("Stopping after the current test...", "bold yellow")

    def _set_run_state(self, running: bool) -> None:
        """Flip the running flag and the Stop button together (main thread only)."""
        self._run_active = running
        self.query_one("#btn-dbg-stop", Button).disabled = not running

    @on(Button.Pressed, "#btn-dbg-setup")
    def _on_setup(self) -> None:
        """Run script-level setup commands."""
        if not self._script.setup:
            self._set_status("No setup commands", "dim")
            return
        self._run_cmds(self._script.setup, "Setup")

    @on(Button.Pressed, "#btn-dbg-teardown")
    def _on_teardown(self) -> None:
        """Run script-level teardown commands."""
        if not self._script.teardown:
            self._set_status("No teardown commands", "dim")
            return
        self._run_cmds(self._script.teardown, "Teardown")

    @on(Button.Pressed, "#btn-dbg-log")
    def _on_log(self) -> None:
        """Open the debug log with the system default application, through the gated opener."""
        self._ctx.fs.open_file(self._log_path)

    @on(Button.Pressed, "#btn-dbg-help")
    def _on_help(self) -> None:
        """Open the protocol-testing help page, at this screen's section.

        The screen explains none of itself otherwise: what ``{name}``
        means in the JSON file field, that a list needs one row checked,
        what each option does.

        Through dispatch rather than the host's method, so the one
        handler for ``help.open`` serves this button too, in whatever
        frontend the screen is running under.
        """
        self._ctx.internal.dispatch("help.open protocol-testing")

    @on(Button.Pressed, "#btn-dbg-close")
    def _on_close(self) -> None:
        """Close the debug screen."""
        self.dismiss(None)

    @property
    def _log_path(self) -> Path:
        """Path to the proto debug log file."""
        return data_folder(self._ctx.config_path, PROTO) / "debug.log"

    def _log(self, line: str) -> None:
        """Append a line to the debug log file.

        Args:
            line: Text to write (newline appended automatically).
        """
        self._log_lines([line])

    def _log_lines(self, lines: list[str]) -> None:
        """Append multiple lines to the debug log in a single write.

        Uses a persistent file handle during test runs to avoid
        repeated open/close overhead on Windows.

        Args:
            lines: Text lines to write (newlines appended automatically).
        """
        try:
            if self._log_file is not None:
                self._log_file.write("\n".join(lines) + "\n")
                self._log_file.flush()
            else:
                log_path = self._log_path
                ensure_folder(log_path.parent)
                with open(log_path, "a") as f:
                    f.write("\n".join(lines) + "\n")
        except OSError:
            pass

    def _open_log(self) -> None:
        """Open the log file for the duration of a test run."""
        try:
            log_path = self._log_path
            ensure_folder(log_path.parent)
            self._log_file = open(log_path, "a")  # noqa: SIM115 -- persistent log handle
        except OSError:
            self._log_file = None

    def _close_log(self) -> None:
        """Close the persistent log file handle."""
        if self._log_file is not None:
            try:
                self._log_file.close()
            except OSError:
                pass
            self._log_file = None

    def _log_session_header(self, tests: list[TestCase], repeat: int) -> None:
        """Write a session header to the log.

        Args:
            tests: Test cases to be executed.
            repeat: Number of repeat iterations.
        """
        ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        title = self._script.name or self._path.name
        sep = "=" * 80
        self._log_lines(
            [
                sep,
                f"[{ts}] Script: {title} | Tests: {len(tests)} | Repeat: {repeat}",
                sep,
            ]
        )

    def _log_test_result(
        self,
        tc: TestCase,
        passed: bool,
        response: bytes | None,
        elapsed_ms: float,
        vizs: list[VisualizerInfo],
    ) -> None:
        """Write a single test result line to the log.

        Args:
            tc: Test case that was executed.
            passed: Whether the test passed.
            response: Actual response bytes, or None on timeout.
            elapsed_ms: Round-trip time in milliseconds.
            vizs: Active visualizers for formatted output.
        """
        tag = "PASS" if passed else "FAIL"
        tx = format_hex(tc.send_data)
        exp = format_hex(tc.expect_data)
        rx = format_hex(response) if response else "(timeout)"
        lines = [
            f"  [{tag}]  {tc.name}",
            f"         TX:  {tx}",
            f"         EXP: {exp}",
            f"         RX:  {rx}",
            f"         Time: {format_duration(elapsed_ms / 1000)}",
        ]
        # Log visualizer column data
        for viz in vizs:
            tx_spec = viz.format_spec(tc.send_data)
            if tx_spec:
                lines.append(f"         [{viz.name}] TX spec: {tx_spec}")
            tx_hdrs, tx_vals = viz.format_columns(tc.send_data)
            lines.append(
                f"         [{viz.name}] TX: "
                + "  ".join(f"{h}={v}" for h, v in zip(tx_hdrs, tx_vals))
            )
            if response:
                rx_spec = viz.format_spec(response)
                if rx_spec:
                    lines.append(f"         [{viz.name}] RX spec: {rx_spec}")
                hdrs, _, act_vals, _ = viz.diff_columns(response, tc.expect_data, tc.expect_mask)
                lines.append(
                    f"         [{viz.name}] RX: "
                    + "  ".join(f"{h}={v}" for h, v in zip(hdrs, act_vals))
                )
        self._log_lines(lines)

    def _log_summary(
        self, tests: list[TestCase], pass_count: int, fail_count: int, stop_reason: str
    ) -> None:
        """Write a run summary to the log.

        Args:
            tests: Test cases that were executed.
            pass_count: Total passing iterations.
            fail_count: Total failing iterations.
            stop_reason: Why the run ended early (``""`` when it did not).
        """
        total = pass_count + fail_count
        n = len(tests)
        line = f"Summary: {pass_count}/{total} PASS ({n} test{'s' if n > 1 else ''})"
        if stop_reason:
            line += f" -- {stop_reason}"
        self._log_lines([line, "-" * 80, ""])

    @on(Input.Changed, "#input-json-file")
    def _json_field_changed(self, event: Input.Changed) -> None:
        """Say at once when the JSON file name would be refused, with the reason a write gives."""
        result = event.validation_result
        reasons = result.failure_descriptions if result is not None else []
        event.input.tooltip = Text(reasons[0] if reasons else _JSON_FIELD_TIP)
        if reasons:
            self._set_status(f"JSON file: {reasons[0]}", "red")
            self._json_warned = True
        elif self._json_warned:
            self._set_status("")
            self._json_warned = False

    def _set_status(self, text: str, style: str = "") -> None:
        """Update the status bar text.

        Args:
            text: Status message.
            style: Optional Rich style.
        """
        self.query_one("#proto-debug-status", Static).update(Text(text, style=style))

    def _send_proto_cmds(self, cmds: list[str]) -> None:
        """Send a list of protocol commands over serial.

        Each command is encoded, sent, and followed by a read to
        consume any response before the next command.

        Args:
            cmds: Command strings to send.
        """
        ctx = self._ctx
        line_ending = cfg_value(ctx.cfg, "eol")
        enc = cfg_value(ctx.cfg, "encoding")
        for cmd_text in cmds:
            ctx.serial.write((cmd_text + line_ending).encode(enc))
            ctx.serial.read_raw(1000, self._script.frame_gap_ms)

    def _execute_one(self, tc: TestCase) -> bool:
        """Execute a single send/receive cycle for a test case.

        Drains the RX queue, sends test data, reads the response,
        and stores the result.

        Args:
            tc: Test case to execute.

        Returns:
            True if the response matched expectations.
        """
        ctx = self._ctx
        script = self._script

        ctx.serial.drain()
        ctx.serial.write(tc.send_data)

        t0 = time.monotonic()
        response = ctx.serial.read_raw(tc.timeout_ms, script.frame_gap_ms)
        elapsed_ms = (time.monotonic() - t0) * 1000

        if script.strip_ansi:
            response = strip_ansi(response)

        if response:
            passed = match_response(tc.expect_data, response, tc.expect_mask)
            self._results[tc.index] = (response, elapsed_ms, passed)
        else:
            passed = False
            self._results[tc.index] = (None, elapsed_ms, False)

        return passed

    def _show_run_summary(
        self, tests: list[TestCase], pass_count: int, fail_count: int, stop_reason: str = ""
    ) -> None:
        """Update the status bar with a summary after running tests.

        Args:
            tests: Test cases that were executed.
            pass_count: Total passing iterations across all tests.
            fail_count: Total failing iterations across all tests.
            stop_reason: Why the run ended early (``""`` when it did not).
        """
        total = pass_count + fail_count
        n_tests = len(tests)
        label = f"{n_tests} test{'s' if n_tests > 1 else ''}"
        summary = f"{pass_count}/{total} PASS ({label})"
        if stop_reason:
            summary += f" -- {stop_reason}"
        style = "bold bright_green" if fail_count == 0 else "bold red"
        self.app.call_from_thread(self._set_status, summary, style)

    def _update_test_ui(self, tc: TestCase, status: str) -> None:
        """Batch UI update: highlight test, set status, append detail.

        Combines three UI mutations into a single call so that
        ``call_from_thread`` only crosses the thread boundary once
        per test instead of four times.

        Args:
            tc: Test case to display.
            status: Status bar text.
        """
        self._highlight_test(tc)
        self._set_status(status, "bold yellow")
        self._append_test_detail(tc)

    def _get_json_template(self) -> str:
        """Get the JSON filename template from the input field."""
        return self.query_one("#input-json-file", Input).value.strip()

    def _write_json_results(
        self,
        tests: list[TestCase],
        pass_count: int,
        fail_count: int,
        elapsed_ms: float,
        template: str,
    ) -> Text:
        """Write JSON test results to the proto/test/ directory.

        The same document the headless runner and ``/proto.run`` write
        (``build_results`` / ``write_results``).

        Args:
            tests: Test cases that were executed.
            pass_count: Total passing count.
            fail_count: Total failing count.
            elapsed_ms: Total elapsed time in milliseconds.
            template: Filename template from the UI input field.

        Returns:
            The line the detail pane shows: the file written, or why it was
            not, so a refused name is never silent on screen.
        """
        cfg = self._ctx.cfg
        output_dir = data_folder(self._ctx.config_path, PROTO) / PROTO_RESULTS

        test_results = []
        for test in tests:
            if test.index in self._results:
                response, tc_elapsed, passed = self._results[test.index]
                test_results.append(build_test_result(test, response, tc_elapsed, passed))

        config_name = Path(self._ctx.config_path).stem if self._ctx.config_path else ""
        try:
            # The file can be moved or saved another way while the screen is open.
            results = build_results(
                self._script,
                self._path,
                read_script_text(self._path),
                cfg,
                config_name,
                test_results,
                pass_count,
                fail_count,
                elapsed_ms,
            )
            out_path = result_path(output_dir, template, self._path.stem, config_name)
            write_results(results, out_path)
        except (OSError, ValueError) as e:
            self._log(f"Failed to write JSON results: {e}")
            return Text(f"  Failed to write JSON results: {e}", style="red")
        self._log(f"JSON results written to {out_path}")
        return Text(f"  JSON: {out_path.resolve()}", style="dim")

    @work(thread=True)
    def _run_tests(self, tests: list[TestCase]) -> None:
        """Execute one or more test cases in a background thread.

        Runs each test's setup, sends data, reads response, runs
        teardown. Supports repeat count, start delay, and stop-on-error.

        Args:
            tests: List of test cases to execute.
        """
        try:
            repeat = self.app.call_from_thread(self._get_repeat_count)
            delay_s = self.app.call_from_thread(self._get_start_delay)
            stop_on_error = self.app.call_from_thread(self._get_stop_on_error)
            vizs = self.app.call_from_thread(self._get_active_visualizers)
            self._open_log()
            self._log_session_header(tests, repeat)
            self.app.call_from_thread(self._clear_detail)
            total_pass = 0
            total_fail = 0
            stop_reason = ""
            t_start = time.monotonic()
            with self._ctx.serial.io():
                for run_num in range(1, repeat + 1):
                    if repeat > 1:
                        self._log(f"--- Repeat {run_num}/{repeat} ---")

                    if run_num > 1 and delay_s > 0:
                        self.app.call_from_thread(
                            self._set_status,
                            f"Delay {format_duration(delay_s)} ({run_num}/{repeat})...",
                            "bold yellow",
                        )
                        if self._stop_requested.wait(delay_s):
                            stop_reason = "stopped by user"
                            break

                    for ti, tc in enumerate(tests):
                        if self._stop_requested.is_set():
                            stop_reason = "stopped by user"
                            break
                        if tc.setup:
                            self._log(f"  setup: {', '.join(tc.setup)}")
                        self._send_proto_cmds(tc.setup)
                        passed = self._execute_one(tc)

                        # Log the result
                        response, elapsed_ms, _ = self._results[tc.index]
                        self._log_test_result(tc, passed, response, elapsed_ms, vizs)

                        prefix = f"[{run_num}/{repeat}] " if repeat > 1 else ""
                        status = f"{prefix}{tc.name} ({ti + 1}/{len(tests)})..."
                        self.app.call_from_thread(self._update_test_ui, tc, status)

                        if tc.teardown:
                            self._log(f"  teardown: {', '.join(tc.teardown)}")
                        self._send_proto_cmds(tc.teardown)

                        if passed:
                            total_pass += 1
                        else:
                            total_fail += 1

                        if not passed and stop_on_error:
                            stop_reason = "stopped on error"
                            break

                    if stop_reason:
                        break

            total_elapsed_ms = (time.monotonic() - t_start) * 1000
            self._log_summary(tests, total_pass, total_fail, stop_reason)
            self._show_run_summary(tests, total_pass, total_fail, stop_reason)

            # Write JSON results if checkbox is checked
            json_enabled = self.app.call_from_thread(self._get_json_enabled)
            if json_enabled:
                json_template = self.app.call_from_thread(self._get_json_template)
                json_line = self._write_json_results(
                    tests, total_pass, total_fail, total_elapsed_ms, json_template
                )
                # call_from_thread forwards query_one's return value
                # through an untyped bridge, so ty can't see that
                # passing expect_type=RichLog narrows the result.
                log = cast(
                    RichLog,
                    self.app.call_from_thread(self.query_one, "#proto-debug-detail", RichLog),
                )
                self.app.call_from_thread(log.write, json_line)

            # Clear _run_active *on the UI thread* so that any pending
            # SelectionHighlighted events still see _run_active=True and
            # don't call _show_test_detail (which clears the log).
            self.app.call_from_thread(self._set_run_state, False)
        except RuntimeError:
            # call_from_thread fails during app shutdown - ignore
            pass
        except BoundaryException as e:
            # A user .pro script can raise anything: report it in the test log.
            # The ctx.serial.io() around the test loop releases the port.
            diag_log.exception("proto debug test runner raised")
            self._log(f"Test runner error: {type(e).__name__}: {e}{diag_log.traceback_note()}")
        finally:
            try:
                self.app.call_from_thread(self._set_run_state, False)
            except RuntimeError:
                self._run_active = False
            self._close_log()

    @work(thread=True)
    def _run_cmds(self, cmds: list[str], label: str) -> None:
        """Execute a list of setup/teardown commands in a background thread.

        Args:
            cmds: List of command strings.
            label: Label for status display (e.g. "Setup", "Teardown").
        """
        try:
            ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            self._log(f"[{ts}] {label}: {', '.join(cmds)}")

            self.app.call_from_thread(self._set_status, f"{label}: running...", "bold yellow")

            with self._ctx.serial.io():
                self._send_proto_cmds(cmds)

            self._log(f"{label}: done ({len(cmds)} commands)")
            self.app.call_from_thread(
                self._set_status, f"{label}: done ({len(cmds)} commands)", "dim"
            )
        except RuntimeError:
            # call_from_thread fails during app shutdown - exit silently.
            pass
        except BoundaryException as e:
            # A broken setup/teardown step reports to the log, as a test does;
            # the ctx.serial.io() above releases the port.
            diag_log.exception("proto debug %s commands raised", label)
            self._log(f"Command runner error: {type(e).__name__}: {e}{diag_log.traceback_note()}")
