"""Global emergency takeover guard: double-Esc, physical mouse takeover, and global PTT hotkey."""

from __future__ import annotations

import logging
import math
import threading
import time
from typing import Callable

from .config import SkydiveConfig

logger = logging.getLogger("workbuddy_skydive.takeover")


class TakeoverGuard:
    """Monitors global keyboard and mouse events to yield control immediately to the human user."""

    def __init__(
        self,
        config: SkydiveConfig,
        on_interrupt: Callable[[str, str], None] | None = None,
        on_ptt_change: Callable[[bool], None] | None = None,
    ) -> None:
        self.config = config
        self.on_interrupt = on_interrupt
        self.on_ptt_change = on_ptt_change

        self._lock = threading.Lock()
        self._running = False
        self._interrupted = False
        self._interrupt_source = ""
        self._interrupt_reason = ""

        # Track AI execution vs human physical mouse movement
        self._task_active = False
        self._ai_acting = False
        self._last_ai_pos: tuple[int, int] | None = None
        self._last_ai_time: float = 0.0
        self._last_human_anchor: tuple[int, int] | None = None

        # Double-Esc tracking
        self._last_esc_time: float = 0.0
        self._ptt_held = False

        self._kb_listener = None
        self._mouse_listener = None

    @property
    def is_interrupted(self) -> bool:
        with self._lock:
            return self._interrupted

    @property
    def interrupt_source(self) -> str:
        with self._lock:
            return self._interrupt_source

    @property
    def interrupt_reason(self) -> str:
        with self._lock:
            return self._interrupt_reason

    def set_task_active(self, active: bool) -> None:
        """Enable/disable mouse-movement takeover detection (only active while AI is executing a task)."""
        with self._lock:
            self._task_active = active
            self._last_human_anchor = None

    def set_ai_acting(self, acting: bool) -> None:
        with self._lock:
            self._ai_acting = acting
            self._last_ai_time = time.monotonic()
            if not acting:
                # Reset human anchor right after AI finishes a move
                self._last_human_anchor = self._last_ai_pos

    def mark_ai_cursor_target(self, x: int, y: int) -> None:
        with self._lock:
            self._last_ai_pos = (int(x), int(y))
            self._last_ai_time = time.monotonic()

    def clear_interrupt(self) -> None:
        with self._lock:
            self._interrupted = False
            self._interrupt_source = ""
            self._interrupt_reason = ""
            self._last_human_anchor = None

    def trigger_interrupt(self, source: str, reason: str) -> None:
        fire = False
        with self._lock:
            if not self._interrupted:
                self._interrupted = True
                self._interrupt_source = source
                self._interrupt_reason = reason
                self._task_active = False
                fire = True
        if fire:
            logger.warning("Takeover triggered [%s]: %s", source, reason)
            if self.on_interrupt is not None:
                try:
                    self.on_interrupt(source, reason)
                except Exception:
                    logger.exception("on_interrupt callback error")

    def start(self) -> bool:
        if self._running:
            return True
        try:
            from pynput import keyboard, mouse
        except Exception as exc:
            logger.warning("pynput unavailable; global Esc/mouse takeover disabled: %s", exc)
            return False

        self._running = True
        self._kb_listener = keyboard.Listener(
            on_press=self._on_key_press,
            on_release=self._on_key_release,
        )
        self._mouse_listener = mouse.Listener(on_move=self._on_mouse_move)
        self._kb_listener.daemon = True
        self._mouse_listener.daemon = True
        self._kb_listener.start()
        self._mouse_listener.start()
        logger.info("TakeoverGuard started (double-Esc + mouse takeover + F8 PTT)")
        return True

    def stop(self) -> None:
        self._running = False
        for listener in (self._kb_listener, self._mouse_listener):
            if listener is not None:
                try:
                    listener.stop()
                except Exception:
                    pass
        self._kb_listener = None
        self._mouse_listener = None

    def _on_key_press(self, key) -> None:  # noqa: ANN001
        if not self._running:
            return
        try:
            from pynput.keyboard import Key
        except Exception:
            return

        if key == Key.esc:
            now = time.monotonic()
            window = self.config.double_esc_window_ms / 1000.0
            with self._lock:
                prev = self._last_esc_time
                self._last_esc_time = now
            if prev > 0 and (now - prev) <= window:
                self.trigger_interrupt("double_esc", "检测到双击 Esc，已立即暂停并交还控制权")
        elif key == Key.f8:
            if not self._ptt_held:
                self._ptt_held = True
                if self.on_ptt_change is not None:
                    try:
                        self.on_ptt_change(True)
                    except Exception:
                        pass

    def _on_key_release(self, key) -> None:  # noqa: ANN001
        if not self._running:
            return
        try:
            from pynput.keyboard import Key
        except Exception:
            return

        if key == Key.f8 and self._ptt_held:
            self._ptt_held = False
            if self.on_ptt_change is not None:
                try:
                    self.on_ptt_change(False)
                except Exception:
                    pass

    def _on_mouse_move(self, x: int, y: int) -> None:
        if not self._running:
            return
        now = time.monotonic()
        threshold = float(self.config.mouse_takeover_threshold_px)

        with self._lock:
            if not self._task_active or self._interrupted:
                return
            ai_acting = self._ai_acting
            last_ai_pos = self._last_ai_pos
            last_ai_time = self._last_ai_time
            anchor = self._last_human_anchor

            # During AI programmatic cursor move or 200ms settle tail, only trigger on strong counter-drag
            if ai_acting or (now - last_ai_time) < 0.22:
                if last_ai_pos is not None:
                    dist = math.hypot(x - last_ai_pos[0], y - last_ai_pos[1])
                    if dist > max(120.0, threshold * 2.2):
                        should_trigger = True
                    else:
                        self._last_human_anchor = (int(x), int(y))
                        should_trigger = False
                else:
                    should_trigger = False
            else:
                if anchor is None:
                    self._last_human_anchor = (int(x), int(y))
                    should_trigger = False
                else:
                    dist = math.hypot(x - anchor[0], y - anchor[1])
                    should_trigger = dist >= threshold

        if should_trigger:
            self.trigger_interrupt("mouse_takeover", "检测到物理鼠标大幅移动，已暂停并交还控制权")
