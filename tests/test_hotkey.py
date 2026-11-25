"""Tests for the global stop hotkey (Task 11).

``StopHotkey.start()`` needs a real Windows message loop and is exercised live by Task 13, so the
tests here cover the pure parsing and the cheap no-thread paths only.
"""
from __future__ import annotations

import threading

import pytest
from win32con import MOD_ALT, MOD_CONTROL, MOD_SHIFT, VK_F1, VK_F9, VK_F12

from mhxy_trade.hotkey import StopHotkey, parse_hotkey


@pytest.mark.parametrize("text,expected", [
    ("ctrl+alt+f12", (MOD_CONTROL | MOD_ALT, VK_F12)),
    ("shift+q", (MOD_SHIFT, ord("Q"))),
    ("f9", (0, VK_F9)),
    ("q", (0, ord("Q"))),
    ("1", (0, ord("1"))),
    ("CTRL+SHIFT+a", (MOD_CONTROL | MOD_SHIFT, ord("A"))),
    ("alt+F1", (MOD_ALT, VK_F1)),
    ("ctrl + alt + f12", (MOD_CONTROL | MOD_ALT, VK_F12)),
])
def test_parse_hotkey(text, expected):
    assert parse_hotkey(text) == expected


@pytest.mark.parametrize("bad", [
    "",
    "   ",
    "ctrl+",
    "f13",
    "f0",
    "ctrl+alt",
    "ctrl+ab",
    "ctrl+ctrl+f1",
    "ctrl++f1",
    "+f1",
    "!",  # not a letter or digit
])
def test_parse_hotkey_rejects(bad):
    with pytest.raises(ValueError):
        parse_hotkey(bad)


def test_parse_hotkey_accepts_no_modifier():
    assert parse_hotkey("f9") == (0, VK_F9)


def test_stop_hotkey_parse_error_propagates():
    with pytest.raises(ValueError):
        StopHotkey("f13", threading.Event())


def test_stop_hotkey_close_before_start_is_noop():
    StopHotkey("f9", threading.Event()).close()
