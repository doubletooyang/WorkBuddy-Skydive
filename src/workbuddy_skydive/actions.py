"""Cross-application Windows desktop action execution with smooth cursor glide & Chinese text support."""

from __future__ import annotations

import ctypes
import os
import subprocess
import time
from typing import Any, Callable

import pyautogui
import pyperclip

from .dpi import enable_per_monitor_dpi
from .vision import get_cursor_physical, list_visible_windows

# We use our own TakeoverGuard (double-Esc + physical mouse movement + voice stop)
pyautogui.FAILSAFE = False
pyautogui.PAUSE = 0.02

_KEY_ALIASES = {
    "cmd": "ctrl",
    "command": "ctrl",
    "control": "ctrl",
    "meta": "win",
    "super": "win",
    "windows": "win",
    "esc": "escape",
    "return": "enter",
    "del": "delete",
    "pgup": "pageup",
    "pgdn": "pagedown",
}

_SAFE_APP_ALIASES = {
    "notepad": "notepad.exe",
    "记事本": "notepad.exe",
    "calc": "calc.exe",
    "计算器": "calc.exe",
    "explorer": "explorer.exe",
    "文件资源管理器": "explorer.exe",
    "mspaint": "mspaint.exe",
    "画图": "mspaint.exe",
    "edge": "msedge",
    "msedge": "msedge",
    "chrome": "chrome",
    "settings": "ms-settings:",
    "设置": "ms-settings:",
}


class ActionInterruptedError(RuntimeError):
    """Raised immediately when the user takes over mid-action."""


class DesktopActionExecutor:
    """Executes Windows keyboard/mouse actions while cooperating with TakeoverGuard."""

    def __init__(self, takeover_guard: Any | None = None) -> None:
        enable_per_monitor_dpi()
        self.takeover_guard = takeover_guard

    def _check_interrupted(self) -> None:
        if self.takeover_guard is not None and self.takeover_guard.is_interrupted:
            raise ActionInterruptedError(self.takeover_guard.interrupt_reason or "User interrupted")

    def _notify_ai_move(self, x: int, y: int) -> None:
        if self.takeover_guard is not None:
            self.takeover_guard.mark_ai_cursor_target(x, y)

    def _set_ai_acting(self, active: bool) -> None:
        if self.takeover_guard is not None:
            self.takeover_guard.set_ai_acting(active)

    def move_smooth(self, x: int, y: int, duration: float = 0.22) -> None:
        """Glide the cursor smoothly toward (x, y) while allowing instant mid-flight interruption."""
        self._check_interrupted()
        sx, sy = get_cursor_physical()
        steps = max(4, int(duration / 0.015))
        self._set_ai_acting(True)
        try:
            for i in range(1, steps + 1):
                self._check_interrupted()
                t = i / float(steps)
                # Ease-out cubic for natural Skydive-like feel
                ease = 1.0 - (1.0 - t) ** 3
                nx = int(round(sx + (x - sx) * ease))
                ny = int(round(sy + (y - sy) * ease))
                self._notify_ai_move(nx, ny)
                ctypes.windll.user32.SetCursorPos(nx, ny)
                time.sleep(duration / steps)
        finally:
            self._set_ai_acting(False)

    def click(
        self,
        x: int,
        y: int,
        button: str = "left",
        clicks: int = 1,
        glide_duration: float = 0.20,
    ) -> dict[str, Any]:
        self._check_interrupted()
        self.move_smooth(x, y, duration=glide_duration)
        self._check_interrupted()
        self._set_ai_acting(True)
        try:
            self._notify_ai_move(x, y)
            pyautogui.click(x=x, y=y, clicks=clicks, interval=0.08, button=button)
        finally:
            self._set_ai_acting(False)
        return {"ok": True, "action": "click", "x": x, "y": y, "button": button, "clicks": clicks}

    def drag(
        self,
        x1: int,
        y1: int,
        x2: int,
        y2: int,
        duration: float = 0.35,
        button: str = "left",
    ) -> dict[str, Any]:
        self._check_interrupted()
        self.move_smooth(x1, y1, duration=0.16)
        self._check_interrupted()
        self._set_ai_acting(True)
        try:
            self._notify_ai_move(x1, y1)
            pyautogui.mouseDown(x=x1, y=y1, button=button)
            steps = max(6, int(duration / 0.02))
            for i in range(1, steps + 1):
                if self.takeover_guard is not None and self.takeover_guard.is_interrupted:
                    pyautogui.mouseUp(button=button)
                    raise ActionInterruptedError(self.takeover_guard.interrupt_reason or "User interrupted")
                t = i / float(steps)
                nx = int(round(x1 + (x2 - x1) * t))
                ny = int(round(y1 + (y2 - y1) * t))
                self._notify_ai_move(nx, ny)
                ctypes.windll.user32.SetCursorPos(nx, ny)
                time.sleep(duration / steps)
            pyautogui.mouseUp(x=x2, y=y2, button=button)
        finally:
            self._set_ai_acting(False)
        return {"ok": True, "action": "drag", "from": [x1, y1], "to": [x2, y2]}

    def scroll(self, clicks: int, x: int | None = None, y: int | None = None) -> dict[str, Any]:
        self._check_interrupted()
        if x is not None and y is not None:
            self.move_smooth(x, y, duration=0.14)
        self._check_interrupted()
        self._set_ai_acting(True)
        try:
            pyautogui.scroll(int(clicks))
        finally:
            self._set_ai_acting(False)
        return {"ok": True, "action": "scroll", "clicks": int(clicks), "x": x, "y": y}

    def type_text(
        self,
        text: str,
        press_enter: bool = False,
        clear_first: bool = False,
    ) -> dict[str, Any]:
        """Type arbitrary text (including Chinese/Unicode) via safe clipboard paste + restore."""
        self._check_interrupted()
        self._set_ai_acting(True)
        try:
            if clear_first:
                pyautogui.hotkey("ctrl", "a")
                time.sleep(0.04)
                pyautogui.press("backspace")
                time.sleep(0.04)

            use_clipboard = any(ord(ch) > 127 for ch in text) or "\n" in text or len(text) > 16
            if not use_clipboard:
                pyautogui.write(text, interval=0.015)
            else:
                prev_clip: str | None = None
                try:
                    prev_clip = pyperclip.paste()
                except Exception:
                    prev_clip = None
                try:
                    pyperclip.copy(text)
                    time.sleep(0.05)
                    pyautogui.hotkey("ctrl", "v")
                    time.sleep(0.08)
                finally:
                    if prev_clip is not None:
                        try:
                            pyperclip.copy(prev_clip)
                        except Exception:
                            pass

            if press_enter:
                time.sleep(0.04)
                pyautogui.press("enter")
        finally:
            self._set_ai_acting(False)
        return {"ok": True, "action": "type_text", "length": len(text), "press_enter": press_enter}

    def hotkey(self, keys: list[str]) -> dict[str, Any]:
        self._check_interrupted()
        normalized = [_KEY_ALIASES.get(k.strip().lower(), k.strip().lower()) for k in keys if k.strip()]
        if not normalized:
            return {"ok": False, "error": "No keys provided"}
        self._set_ai_acting(True)
        try:
            if len(normalized) == 1:
                pyautogui.press(normalized[0])
            else:
                pyautogui.hotkey(*normalized)
        finally:
            self._set_ai_acting(False)
        return {"ok": True, "action": "hotkey", "keys": normalized}

    def focus_window(self, title_substring: str) -> dict[str, Any]:
        """Bring a visible top-level window matching title_substring to the foreground."""
        self._check_interrupted()
        target = title_substring.strip().lower()
        wins = list_visible_windows(limit=40)
        matched = None
        for w in wins:
            if target in w["title"].lower():
                matched = w
                break
        if matched is None:
            return {"ok": False, "error": f"No visible window matching {title_substring!r}", "windows": [w["title"] for w in wins[:10]]}

        hwnd = int(matched["hwnd"])
        user32 = ctypes.windll.user32
        SW_RESTORE = 9
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, SW_RESTORE)
        # Brief Alt key tap unlocks SetForegroundWindow on Windows
        try:
            user32.keybd_event(0x12, 0, 0, 0)
            user32.keybd_event(0x12, 0, 2, 0)
        except Exception:
            pass
        user32.SetForegroundWindow(hwnd)
        time.sleep(0.15)
        return {"ok": True, "action": "focus_window", "title": matched["title"], "hwnd": hwnd}

    def open_target(self, target: str) -> dict[str, Any]:
        """Open a common Windows app alias, local file, or http(s) URL."""
        self._check_interrupted()
        t = target.strip()
        resolved = _SAFE_APP_ALIASES.get(t.lower(), t)
        if resolved.startswith(("http://", "https://", "ms-settings:")):
            os.startfile(resolved)  # type: ignore[attr-defined]
            time.sleep(0.35)
            return {"ok": True, "action": "open_target", "target": resolved}
        if resolved.lower().endswith(".exe") or resolved in ("msedge", "chrome"):
            subprocess.Popen(
                ["cmd", "/c", "start", "", resolved],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            time.sleep(0.45)
            return {"ok": True, "action": "open_target", "target": resolved}
        if os.path.exists(resolved):
            os.startfile(resolved)  # type: ignore[attr-defined]
            time.sleep(0.35)
            return {"ok": True, "action": "open_target", "target": resolved}
        return {"ok": False, "error": f"Unsupported or non-existent target: {target!r}"}
