"""Branded application icon: one loader for the window, taskbar and tray.

Why this module exists: on the first show after a Windows login the taskbar
button came up with the generic "blank application" picture instead of the
StockAlert icon. That picture is not a missing file. It is the icon Qt
registers on its *window class* (``IDI_APPLICATION``) because the frozen exe
carries no resource named ``IDI_ICON1``, and the taskbar falls back to the
class icon whenever it does not get a usable per-window icon in time. It
could not be reproduced on a warm system, only from the Startup folder at
login, so the fix does not depend on knowing which step lost the race:

1. ``load_app_icon`` prefers the multi-size ``.ico`` (bitmaps already
   rendered) over the SVG, which has to go through Qt's SVG plugin first.
2. ``apply_native_class_icon`` replaces the generic class icon with the
   branded one using plain Win32, so the fallback itself is correct.
3. ``MainWindow.showEvent`` pushes the window icon to the shell again after
   each show, which makes the taskbar re-read it.
"""

from __future__ import annotations

import ctypes
import logging
import sys
from pathlib import Path
from typing import TYPE_CHECKING

from PyQt6.QtGui import QIcon

from stockalert.core.paths import get_bundled_assets_dir

if TYPE_CHECKING:
    from PyQt6.QtWidgets import QWidget

logger = logging.getLogger(__name__)

ICO_FILENAME = "stock_alert.ico"
SVG_FILENAME = "stock_trend.svg"

# Win32 constants
_IMAGE_ICON = 1
_LR_LOADFROMFILE = 0x0010
_SM_CXICON = 11
_SM_CYICON = 12
_SM_CXSMICON = 49
_SM_CYSMICON = 50
_GCLP_HICON = -14
_GCLP_HICONSM = -34

# Icon handles installed on the window class must outlive every window of
# that class, so they are held for the life of the process and never freed.
_class_icon_handles: list[int] = []


def find_ico_path() -> Path | None:
    """Locate the bundled multi-size ``.ico`` file.

    Returns:
        Path to the icon file, or None if it is not bundled.
    """
    ico_path = get_bundled_assets_dir() / ICO_FILENAME
    return ico_path if ico_path.exists() else None


def _find_svg_path() -> Path | None:
    """Locate the bundled SVG icon (frozen builds keep a copy under lib/)."""
    assets_dir = get_bundled_assets_dir()
    candidates = (
        assets_dir / SVG_FILENAME,
        assets_dir / "lib" / "stockalert" / "ui" / "assets" / SVG_FILENAME,
        assets_dir / "src" / "stockalert" / "ui" / "assets" / SVG_FILENAME,
    )
    for candidate in candidates:
        if candidate.exists():
            return candidate
    return None


def load_app_icon() -> QIcon:
    """Load the branded application icon.

    Prefers the ``.ico`` because every size in it is a finished bitmap. The
    SVG is only a fallback: it must be rendered by Qt's SVG plugin at the
    moment the shell asks for it, and at login that render can come back
    empty.

    Returns:
        The branded icon, or a null QIcon if no icon file is bundled.
    """
    ico_path = find_ico_path()
    if ico_path is not None:
        icon = QIcon(str(ico_path))
        if icon.availableSizes():
            logger.info(f"Loaded app icon from {ico_path}")
            return icon
        logger.warning(f"ICO at {ico_path} has no readable sizes")

    svg_path = _find_svg_path()
    if svg_path is not None:
        icon = QIcon(str(svg_path))
        if not icon.isNull():
            logger.info(f"Loaded app icon from {svg_path}")
            return icon

    logger.warning("No app icon file found")
    return QIcon()


def apply_native_class_icon(window: QWidget) -> bool:
    """Replace the generic icon on the window's Win32 class with the branded one.

    Qt registers its top-level window class with ``IDI_APPLICATION`` when the
    exe has no ``IDI_ICON1`` resource. The taskbar shows that class icon
    whenever it has no per-window icon to use, which is the blank picture
    users saw at login. Loading the ``.ico`` with ``LoadImageW`` and storing
    it on the class makes that fallback the branded icon. The class is shared
    by every top-level window in the process, so dialogs are covered too.

    Args:
        window: Any top-level window; its native handle is created if needed.

    Returns:
        True if the class icon was replaced, False otherwise (non-Windows,
        missing icon file, or a Win32 failure).
    """
    if sys.platform != "win32":
        return False

    ico_path = find_ico_path()
    if ico_path is None:
        logger.warning("Cannot set native class icon: icon file not bundled")
        return False

    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)

        user32.LoadImageW.argtypes = [
            ctypes.c_void_p,
            ctypes.c_wchar_p,
            ctypes.c_uint,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_uint,
        ]
        user32.LoadImageW.restype = ctypes.c_void_p
        user32.SetClassLongPtrW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p]
        user32.SetClassLongPtrW.restype = ctypes.c_void_p
        user32.GetSystemMetrics.argtypes = [ctypes.c_int]
        user32.GetSystemMetrics.restype = ctypes.c_int

        hwnd = int(window.winId())
        if not hwnd:
            logger.warning("Cannot set native class icon: window has no handle")
            return False

        applied = False
        for index, cx_metric, cy_metric in (
            (_GCLP_HICON, _SM_CXICON, _SM_CYICON),
            (_GCLP_HICONSM, _SM_CXSMICON, _SM_CYSMICON),
        ):
            handle = user32.LoadImageW(
                None,
                str(ico_path),
                _IMAGE_ICON,
                user32.GetSystemMetrics(cx_metric),
                user32.GetSystemMetrics(cy_metric),
                _LR_LOADFROMFILE,
            )
            if not handle:
                logger.warning(
                    f"LoadImageW failed for {ico_path} (error {ctypes.get_last_error()})"
                )
                continue
            _class_icon_handles.append(handle)
            user32.SetClassLongPtrW(hwnd, index, handle)
            applied = True

        if applied:
            logger.info(f"Set native window class icon from {ico_path}")
        return applied
    except Exception:
        logger.exception("Failed to set native window class icon")
        return False
