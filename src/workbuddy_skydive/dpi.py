"""Windows Per-Monitor DPI awareness and window capture-exclusion utilities."""

from __future__ import annotations

import ctypes
import os
from dataclasses import dataclass

# Windows constants
_DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = ctypes.c_void_p(-4)
_WDA_NONE = 0x00000000
_WDA_EXCLUDEFROMCAPTURE = 0x00000011
_GWL_EXSTYLE = -20
_WS_EX_LAYERED = 0x00080000
_WS_EX_TRANSPARENT = 0x00000020
_WS_EX_NOACTIVATE = 0x08000000
_WS_EX_TOOLWINDOW = 0x00000080

_dpi_initialized = False


@dataclass(frozen=True)
class ScreenGeometry:
    left: int
    top: int
    width: int
    height: int
    scale_factor: float = 1.0


def enable_per_monitor_dpi() -> bool:
    """Enable Per-Monitor-V2 DPI awareness so mss, UIA, and mouse coordinates match physical pixels."""
    global _dpi_initialized
    if _dpi_initialized or os.name != "nt":
        return True
    try:
        user32 = ctypes.windll.user32
        if hasattr(user32, "SetProcessDpiAwarenessContext"):
            res = user32.SetProcessDpiAwarenessContext(_DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2)
            if res:
                _dpi_initialized = True
                return True
    except Exception:
        pass
    try:
        shcore = ctypes.windll.shcore
        # PROCESS_PER_MONITOR_DPI_AWARE = 2
        shcore.SetProcessDpiAwareness(2)
        _dpi_initialized = True
        return True
    except Exception:
        pass
    try:
        ctypes.windll.user32.SetProcessDPIAware()
        _dpi_initialized = True
        return True
    except Exception:
        return False


def get_primary_screen_physical() -> ScreenGeometry:
    """Return primary display geometry in physical pixels (after enabling DPI awareness)."""
    enable_per_monitor_dpi()
    if os.name != "nt":
        return ScreenGeometry(0, 0, 1920, 1080, 1.0)
    user32 = ctypes.windll.user32
    width = int(user32.GetSystemMetrics(0))
    height = int(user32.GetSystemMetrics(1))
    scale = 1.0
    try:
        dpi = int(user32.GetDpiForSystem())
        if dpi > 0:
            scale = dpi / 96.0
    except Exception:
        pass
    return ScreenGeometry(0, 0, width, height, scale)


def get_virtual_screen_physical() -> ScreenGeometry:
    """Return full virtual desktop bounding box across all monitors in physical pixels."""
    enable_per_monitor_dpi()
    if os.name != "nt":
        return ScreenGeometry(0, 0, 1920, 1080, 1.0)
    user32 = ctypes.windll.user32
    left = int(user32.GetSystemMetrics(76))    # SM_XVIRTUALSCREEN
    top = int(user32.GetSystemMetrics(77))     # SM_YVIRTUALSCREEN
    width = int(user32.GetSystemMetrics(78))   # SM_CXVIRTUALSCREEN
    height = int(user32.GetSystemMetrics(79))  # SM_CYVIRTUALSCREEN
    scale = get_primary_screen_physical().scale_factor
    return ScreenGeometry(left, top, width, height, scale)


def make_hwnd_click_through(hwnd: int) -> bool:
    """Apply WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE so mouse clicks pass right through."""
    if os.name != "nt" or not hwnd:
        return False
    try:
        user32 = ctypes.windll.user32
        get_wl = user32.GetWindowLongPtrW if hasattr(user32, "GetWindowLongPtrW") else user32.GetWindowLongW
        set_wl = user32.SetWindowLongPtrW if hasattr(user32, "SetWindowLongPtrW") else user32.SetWindowLongW
        style = get_wl(ctypes.c_void_p(hwnd), _GWL_EXSTYLE)
        new_style = style | _WS_EX_LAYERED | _WS_EX_TRANSPARENT | _WS_EX_NOACTIVATE | _WS_EX_TOOLWINDOW
        set_wl(ctypes.c_void_p(hwnd), _GWL_EXSTYLE, new_style)
        return True
    except Exception:
        return False


def set_hwnd_exclude_from_capture(hwnd: int, exclude: bool = True) -> bool:
    """Hide overlay HWND from screen capture (Windows 10 2004+/11) while keeping it visible to the user."""
    if os.name != "nt" or not hwnd:
        return False
    try:
        affinity = _WDA_EXCLUDEFROMCAPTURE if exclude else _WDA_NONE
        res = ctypes.windll.user32.SetWindowDisplayAffinity(ctypes.c_void_p(hwnd), ctypes.c_uint(affinity))
        return bool(res)
    except Exception:
        return False
