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
