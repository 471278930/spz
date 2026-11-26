"""The input probe is a standalone script (it imports pywin32), so inspect it without importing it."""

import ast
import py_compile
from pathlib import Path

PROBE = Path(__file__).resolve().parent.parent / "tools" / "input_probe.py"


def test_input_probe_compiles():
    py_compile.compile(str(PROBE), doraise=True)


def test_set_cursor_pos_calls_pass_one_xy_tuple():
    tree = ast.parse(PROBE.read_text(encoding="utf-8"))
    calls = [node for node in ast.walk(tree)
             if isinstance(node, ast.Call)
             and isinstance(node.func, ast.Attribute)
             and node.func.attr == "SetCursorPos"]
    assert len(calls) == 2
    for call in calls:
        assert len(call.args) == 1, "pywin32 SetCursorPos takes one (x, y) tuple"
        assert isinstance(call.args[0], ast.Tuple)
        assert len(call.args[0].elts) == 2


def _function(tree: ast.Module, name: str) -> ast.FunctionDef:
    return next(node for node in ast.walk(tree)
                if isinstance(node, ast.FunctionDef) and node.name == name)


def test_click_helpers_require_the_window_to_stay_in_front():
    # The retry can double-click a tab on each of four attempts plus one warm-up click, so the
    # helpers that bypass LiveGame.click must re-check the foreground instead of sending input into
    # whatever window is now in front.
    tree = ast.parse(PROBE.read_text(encoding="utf-8"))
    for name in ("_click_setcursor", "_click_postmessage"):
        guards = [node for node in ast.walk(_function(tree, name))
                  if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                  and node.func.id == "_require_foreground"]
        assert guards, f"{name} must refuse when the game window left the foreground"
    window_ok = [node for node in ast.walk(_function(tree, "_require_foreground"))
                 if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                 and node.func.attr == "window_ok"]
    assert window_ok, "_require_foreground must check game.window_ok()"
