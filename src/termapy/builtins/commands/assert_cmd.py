"""Built-in plugin: /assert, one check of a variable's value or a field of its JSON.

Named assert_cmd.py because ``assert`` is a Python keyword.

A check is one comparison: a variable name, with a dotted path into its
JSON, an operator from ``scripting.ASSERT_OPS`` and a value
(registry ``assert-one-comparison``).  A miss fails the line, so
``termapy --run`` exits 1: ``/assert`` also stops the script, while
``/assert.soft`` lets it go on.  ``/assert.results`` reports every check
since the script started, failing when one failed.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

from termapy.matching import closest, did_you_mean
from termapy.plugins import CmdResult, Command, UsageError
from termapy.scripting import ASSERT_OPS, check, check_value
from termapy.variables import (
    expand_vars,
    is_variable_name,
    resolve_one,
    unknown_names,
    variable_names,
)

if TYPE_CHECKING:
    from termapy.plugins import PluginContext

# The checks since the outermost script started, in ctx.ns("assert").
_NS = "assert"
_CHECKS = "checks"

# Where the message starts: msg= standing apart, to the end of the line.
_MSG_RE = re.compile(r"(?<!\S)msg\s*=\s*", re.IGNORECASE)

# A name written as $(R) or $(R).data.x: /assert reads the variable itself.
_WRAPPED_RE = re.compile(r"\$\(([^)]*)\)(.*)")

# ── Lifecycle hook ───────────────────────────────────────────────────────────


def on_script_start(ctx: PluginContext) -> None:
    """Start the outermost script with no checks recorded.

    A nested ``/run`` does not fire it, so the checks of the scripts it
    runs count toward the outer script's ``/assert.results``.
    """
    ctx.ns(_NS).pop(_CHECKS, None)


# ── Handlers ─────────────────────────────────────────────────────────────────
# A handler's docstring is its developer help: /help.dev <command> prints it
# and developer /search indexes it, so keep it true (registry handler-docstring).


def _handler(ctx: PluginContext, args: str) -> CmdResult:
    """Check a value; a miss, or a line that is no check, fails and stops the script."""
    try:
        result = _assert(ctx, args, soft=False)
    except UsageError:
        _stop_script(ctx)
        raise
    if not result.success:
        _stop_script(ctx)
    return result


def _handler_soft(ctx: PluginContext, args: str) -> CmdResult:
    """Check a value; a miss fails the line, and the script goes on."""
    return _assert(ctx, args, soft=True)


def _handler_results(ctx: PluginContext, args: str) -> CmdResult:
    """Report the checks since the script started; fail when any failed.

    The value is the count that failed; ``data`` has the counts and every
    check in the order it ran, passed or not, for an agent or a pytest run
    reading ``--json``.  A pass has no reason and a check without ``msg=``
    no message: each is ``null``, a fact the check does not have.
    """
    checks: list[dict[str, Any]] = [dict(row) for row in ctx.ns(_NS).get(_CHECKS, ())]
    failures = [row for row in checks if not row["passed"]]
    total = len(checks)
    passed = total - len(failures)
    data = {"passed": passed, "failed": len(failures), "total": total, "checks": checks}
    if not checks:
        ctx.io.result("No checks run.")
        return CmdResult.ok(value=0, data=data)
    if not failures:
        ctx.io.result(f"PASS  {passed}/{total}  All tests pass", "green")
        return CmdResult.ok(value=0, data=data)
    noun = "test fails" if len(failures) == 1 else "tests fail"
    lines = [f"FAIL  {passed}/{total}  {len(failures)} {noun}"]
    lines += [f"  FAIL  {row['msg'] or row['check']}: {row['reason']}" for row in failures]
    return CmdResult.fail(msg="\n".join(lines), value=len(failures), data=data)


def _handler_reset(ctx: PluginContext, args: str) -> CmdResult:
    """Clear the checks recorded so far; the value is how many."""
    count = len(ctx.ns(_NS).pop(_CHECKS, ()))
    noun = "check" if count == 1 else "checks"
    ctx.io.result(f"Cleared {count} {noun}." if count else "No checks to clear.")
    return CmdResult.ok(value=count)


# ── Helpers ──────────────────────────────────────────────────────────────────


def _assert(ctx: PluginContext, args: str, *, soft: bool) -> CmdResult:
    """Run one check and record it: a PASS line on a pass, a failure on a miss.

    A line that is not a check (a wrong count of words, a left side that
    cannot name a variable, an unknown operator or variable, a second
    operator in the value, a value that is not a number or a regex where
    the operator needs one) fails as a command error and is not recorded.
    """
    # Hand-rolled, not params: the keyword normalizer reads "B == 5" as the
    # keyword "B=" (scripting._KW_NORMALIZE_RE).  raw_args keeps a "> 5" from
    # being read as a redirect, so $(NAME) in the value is expanded here.
    head, msg = args, ""
    found_msg = _MSG_RE.search(args)
    if found_msg:
        head, msg = args[: found_msg.start()], expand_vars(ctx, args[found_msg.end() :].strip())
    parts = head.split(None, 2)
    if len(parts) < 3:
        raise UsageError()
    target, op, expected = parts[0], parts[1].lower(), parts[2].strip()
    wrapped = _WRAPPED_RE.fullmatch(target)
    if wrapped:
        target = wrapped[1] + wrapped[2]
    if not is_variable_name(target.split(".")[0]):
        command = f"{ctx.prefix}assert{'.soft' if soft else ''}"
        return CmdResult.fail(
            msg=f"Invalid variable name: {target} (the left side names a variable: "
            f"$(X) <- {ctx.prefix}cmd, then {command} X {parts[1]} {expected})"
        )
    if op not in ASSERT_OPS:
        return CmdResult.fail(
            msg=f"Unknown operator: {parts[1]}{did_you_mean(closest(op, ASSERT_OPS))}"
        )
    second = _second_operator(expected)
    if second:
        return CmdResult.fail(
            msg=f'One comparison per check: "{second}" starts another (quote text that has it)'
        )
    missing = unknown_names(ctx, expected)
    if missing:
        return _unknown_variable(ctx, missing[0], spelled=f"$({missing[0]})")
    expected = expand_vars(ctx, expected)
    comparison = f"{target} {op} {expected}"
    label = msg or comparison
    name, keys = _split_target(ctx, target)
    if name is None:
        return _unknown_variable(ctx, target.split(".")[0])
    try:
        actual, from_json = check_value(resolve_one(ctx, name) or "", name, keys)
        reason = check(actual, op, expected, from_json=from_json)
    except LookupError as e:
        reason = str(e)
    except ValueError as e:
        return CmdResult.fail(msg=str(e))
    # The row /assert.results publishes: null for a fact the check lacks.
    ctx.ns(_NS).setdefault(_CHECKS, []).append(
        {"passed": reason is None, "msg": msg or None, "check": comparison, "reason": reason}
    )
    if reason is None:
        ctx.io.result(f"PASS  {label}", "green")
        return CmdResult.ok(value=True)
    return CmdResult.fail(msg=f"Assert failed: {label}: {reason}", value=False)


def _stop_script(ctx: PluginContext) -> None:
    """Stop the running .run script, as a missed ``/expect`` does: the lines after a guard rely on it."""
    if ctx.internal.in_script():
        ctx.internal.script_stop_event.set()


def _second_operator(expected: str) -> str:
    """The operator in an unquoted value that would start a second comparison, or ``""``.

    Only an operator counts: and, or, not and arithmetic signs are text,
    as device replies hold them (``not ready``).
    """
    if expected.startswith('"'):
        return ""
    tokens = expected.split()
    if len(tokens) < 2:
        return ""
    return next((token for token in tokens if token.lower() in ASSERT_OPS), "")


def _split_target(ctx: PluginContext, target: str) -> tuple[str | None, list[str]]:
    """``target`` as a variable name and the JSON path after it.

    The longest dotted prefix that names a variable wins, so a built-in
    name with a dot (``PORT.STATE``) reads whole.

    Returns:
        The name and the path; ``None`` for the name when no prefix names one.
    """
    keys = target.split(".")
    for end in range(len(keys), 0, -1):
        name = ".".join(keys[:end])
        if resolve_one(ctx, name) is not None:
            return name, keys[end:]
    return None, []


def _unknown_variable(ctx: PluginContext, name: str, *, spelled: str = "") -> CmdResult:
    """The failure for a name that names no variable, with the names it most likely meant.

    ``spelled`` is the name as the line wrote it, ``$(NAME)`` in the value;
    the checked name is written bare.
    """
    hint = did_you_mean(closest(name, variable_names(ctx)))
    return CmdResult.fail(msg=f"Unknown variable: {spelled or name}{hint}")


# ── COMMAND (must be at end of file) ──────────────────────────────────────────
COMMAND = Command(
    group="scripting",
    name="assert",
    args="<name> <op> <value> {msg=<text>}",
    help="Check a variable or a field of its JSON; a miss fails and stops the script.",
    intro=(
        "One-line checks on what a command or the device answered, so a script "
        "verifies its results and reports them without a test framework."
    ),
    long_help=(
        "Compare a variable with a value.  <name> is a variable, written\n"
        "without $( ); a dotted path reads a field of its JSON, and a\n"
        "number is a list position, counted from 0:\n"
        "\n"
        "  $(R) <- {prefix}port.info --json\n"
        "  {prefix}assert R.success == true\n"
        "  {prefix}assert R.data.baud_rate >= 9600 msg=Baud rate set\n"
        "\n"
        "<op> is one of == != < <= > >= matches contains.  A JSON value\n"
        "compares in its own type; a variable's text is read as a number\n"
        "or a boolean when the value is written as one.  < <= > >= take\n"
        "numbers; matches searches text for a regex; contains finds a\n"
        "substring, a list item or an object's key.  <value> runs to msg=\n"
        "and expands $(NAME); quote text that holds an operator, since a\n"
        "check is one comparison.  msg= runs to the end of the line and\n"
        "names the check.\n"
        "\n"
        "A pass prints PASS.  A miss fails the line; inside a .run script\n"
        "it stops the script, and termapy --run exits 1.  {prefix}assert.soft\n"
        "fails the line too but lets the script go on; {prefix}assert.results\n"
        "reports them all."
    ),
    handler=_handler,
    raw_args=True,
    sub_commands={
        "soft": Command(
            args="<name> <op> <value> {msg=<text>}",
            help="Check like assert, but the script goes on after a miss.",
            long_help=(
                "The same check as {prefix}assert, and a miss fails the line the\n"
                "same way, with the value false, so termapy --run exits 1; the\n"
                "script runs on to its end.  {prefix}assert.results at the end\n"
                "lists every miss.\n"
                "\n"
                "  {prefix}assert.soft R.data.cells.0 > 3.4 msg=Cell 0 full\n"
                "  {prefix}assert.results"
            ),
            handler=_handler_soft,
            raw_args=True,
        ),
        "results": Command(
            help="Report the checks since the script started; fail when one failed.",
            long_help=(
                "Print PASS with the count when every check passed, or fail\n"
                "with FAIL, the count and each failed check.  The value is how\n"
                "many failed; --json adds each one.  The record starts empty\n"
                "with each script, each config load and {prefix}assert.reset."
            ),
            handler=_handler_results,
        ),
        "reset": Command(
            help="Clear the checks recorded so far.",
            handler=_handler_reset,
        ),
    },
)
