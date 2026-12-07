"""Tests for the branded application icon (window, taskbar, class fallback)."""

from __future__ import annotations

import ctypes
import sys

import pytest
from PyQt6.QtWidgets import QWidget

from stockalert.ui import app_icon

pytestmark = pytest.mark.gui

GCLP_HICON = -14
GCLP_HICONSM = -34
WM_GETICON = 0x007F
ICON_BIG = 1


def test_load_app_icon_prefers_prerendered_ico(qtbot) -> None:
    """The .ico carries finished bitmaps; an SVG-only icon reports no sizes."""
    icon = app_icon.load_app_icon()

    assert not icon.isNull()
    assert icon.availableSizes(), "icon came from the SVG, not the multi-size .ico"


def test_load_app_icon_falls_back_to_svg(qtbot, monkeypatch) -> None:
    """With no .ico bundled the SVG still gives a usable icon."""
    monkeypatch.setattr(app_icon, "find_ico_path", lambda: None)

    assert not app_icon.load_app_icon().isNull()


@pytest.mark.skipif(sys.platform != "win32", reason="Win32 window class icon")
def test_native_class_icon_replaces_generic_fallback(qtbot) -> None:
    """The taskbar's fallback icon must be the branded one, not IDI_APPLICATION."""
    user32 = ctypes.WinDLL("user32")
    user32.GetClassLongPtrW.argtypes = [ctypes.c_void_p, ctypes.c_int]
    user32.GetClassLongPtrW.restype = ctypes.c_void_p

    window = QWidget()
    qtbot.addWidget(window)
    hwnd = int(window.winId())

    assert app_icon.apply_native_class_icon(window) is True

    big = user32.GetClassLongPtrW(hwnd, GCLP_HICON)
    small = user32.GetClassLongPtrW(hwnd, GCLP_HICONSM)
    assert big in app_icon._class_icon_handles
    assert small in app_icon._class_icon_handles


@pytest.mark.skipif(sys.platform != "win32", reason="Win32 window class icon")
def test_native_class_icon_reports_missing_file(qtbot, monkeypatch) -> None:
    """A build without the icon file must fail soft, never raise at startup."""
    monkeypatch.setattr(app_icon, "find_ico_path", lambda: None)
    window = QWidget()
    qtbot.addWidget(window)

    assert app_icon.apply_native_class_icon(window) is False


@pytest.mark.skipif(sys.platform != "win32", reason="Win32 window icon handles")
def test_reasserting_window_icon_resends_it_to_the_shell(qtbot) -> None:
    """Setting the same icon again must issue a fresh WM_SETICON.

    MainWindow.showEvent relies on this to make the taskbar re-read the icon.
    A new native handle after the second call proves Qt did not skip it.
    """
    user32 = ctypes.WinDLL("user32")
    user32.SendMessageW.argtypes = [
        ctypes.c_void_p,
        ctypes.c_uint,
        ctypes.c_void_p,
        ctypes.c_void_p,
    ]
    user32.SendMessageW.restype = ctypes.c_void_p

    window = QWidget()
    qtbot.addWidget(window)
    icon = app_icon.load_app_icon()
    window.setWindowIcon(icon)
    hwnd = int(window.winId())
    first = user32.SendMessageW(hwnd, WM_GETICON, ICON_BIG, 0)

    window.setWindowIcon(icon)
    second = user32.SendMessageW(hwnd, WM_GETICON, ICON_BIG, 0)

    assert first and second
    assert first != second
