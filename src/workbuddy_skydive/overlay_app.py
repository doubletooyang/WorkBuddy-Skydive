"""PySide6 transparent desktop annotation canvas + Skydive-style floating top control capsule."""

from __future__ import annotations

import argparse
import json
import math
import os
import socket
import sys
import threading
import time
from typing import Any

from PySide6.QtCore import QObject, QPoint, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from .dpi import (
    enable_per_monitor_dpi,
    make_hwnd_click_through,
    set_hwnd_exclude_from_capture,
)


class IPCClientSignals(QObject):
    message_received = Signal(dict)
    disconnected = Signal()


class OverlayIPCClient:
    """Background TCP JSON-line client connected to OverlayBridgeServer."""

    def __init__(self, port: int, token: str) -> None:
        self.port = port
        self.token = token
        self.signals = IPCClientSignals()
        self._sock: socket.socket | None = None
        self._send_lock = threading.Lock()
        self._running = False

    def start(self) -> bool:
        try:
            sock = socket.create_connection(("127.0.0.1", self.port), timeout=4.0)
            sock.settimeout(0.6)
            self._sock = sock
            self._running = True
            self.send({"type": "hello", "token": self.token})
            t = threading.Thread(target=self._recv_loop, name="overlay-ipc-recv", daemon=True)
            t.start()
            return True
        except Exception as exc:
            print(f"[overlay] IPC connect failed: {exc}", file=sys.stderr, flush=True)
            return False

    def send(self, payload: dict[str, Any]) -> None:
        raw = (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")
        with self._send_lock:
            if self._sock is None:
                return
            try:
                self._sock.sendall(raw)
            except Exception:
                pass

    def close(self) -> None:
        self._running = False
        with self._send_lock:
            if self._sock is not None:
                try:
                    self._sock.close()
                except Exception:
                    pass
                self._sock = None

    def _recv_loop(self) -> None:
        buf = b""
        while self._running and self._sock is not None:
            try:
                chunk = self._sock.recv(65536)
            except socket.timeout:
                continue
            except OSError:
                break
            if not chunk:
                break
            buf += chunk
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                if not line.strip():
                    continue
                try:
                    msg = json.loads(line.decode("utf-8"))
                    self.signals.message_received.emit(msg)
                except Exception:
                    pass
        self.signals.disconnected.emit()


class AudioLevelBars(QWidget):
    """Compact 5-bar animated voice level indicator inside the top capsule."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedSize(28, 18)
        self._level = 0.0
        self._phase = 0.0
        self._muted = False

    def set_level(self, level: float) -> None:
        self._level = max(0.0, min(1.0, float(level)))
        self._phase += 0.45
        self.update()

    def set_muted(self, muted: bool) -> None:
        self._muted = muted
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802, ANN001
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        bar_w = 3
        gap = 3
        total_w = 5 * bar_w + 4 * gap
        start_x = (self.width() - total_w) / 2.0
        weights = [0.55, 0.85, 1.0, 0.80, 0.50]

        for i, w in enumerate(weights):
            if self._muted:
                h = 3.0
                color = QColor(100, 116, 139, 170)
            else:
                wave = 0.72 + 0.28 * math.sin(self._phase + i * 1.1)
                h = max(3.0, min(16.0, 3.0 + 13.0 * self._level * w * wave))
                color = QColor(56, 189, 248) if self._level > 0.08 else QColor(148, 163, 184, 180)
            x = start_x + i * (bar_w + gap)
            y = (self.height() - h) / 2.0
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(color)
            p.drawRoundedRect(QRectF(x, y, bar_w, h), 1.5, 1.5)


class AnnotationCanvas(QWidget):
    """Full-screen transparent click-through canvas for Skydive-style boxes, arrows, rings, and hints."""

    def __init__(self, exclude_from_capture: bool = True) -> None:
        super().__init__(None)
        self._exclude_from_capture = exclude_from_capture
        self._annotations: list[dict[str, Any]] = []
        self._phase = 0.0
        self._expires_at: float | None = None

        self.setWindowTitle("WorkBuddy Skydive Overlay")
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowTransparentForInput
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)

        screen = QApplication.primaryScreen()
        if screen is not None:
            self.setGeometry(screen.geometry())
        else:
            self.setGeometry(0, 0, 1440, 960)

        self._anim_timer = QTimer(self)
        self._anim_timer.setInterval(33)  # ~30 fps smooth pulse
        self._anim_timer.timeout.connect(self._tick)
        self._anim_timer.start()

    def showEvent(self, event) -> None:  # noqa: N802, ANN001
        super().showEvent(event)
        hwnd = int(self.winId())
        make_hwnd_click_through(hwnd)
        if self._exclude_from_capture:
            set_hwnd_exclude_from_capture(hwnd, True)

    def set_annotations(self, annotations: list[dict[str, Any]], ttl_sec: float | None = None) -> None:
        self._annotations = annotations or []
        self._expires_at = (time.monotonic() + ttl_sec) if (ttl_sec and ttl_sec > 0) else None
        self.update()

    def clear_annotations(self) -> None:
        self._annotations = []
        self._expires_at = None
        self.update()

    def _tick(self) -> None:
        if self._expires_at is not None and time.monotonic() >= self._expires_at:
            self.clear_annotations()
            return
        if self._annotations:
            self._phase = (self._phase + 0.14) % (2.0 * math.pi)
            self.update()

    def _phys_to_local(self, px: float, py: float) -> QPointF:
        """Convert Windows physical screen pixels to this Qt widget's logical coordinates."""
        screen = self.screen() or QApplication.primaryScreen()
        dpr = float(screen.devicePixelRatio()) if screen is not None else 1.0
        geo = self.geometry()
        # Primary monitor starts at (0, 0); scale by 1/dpr then subtract widget logical origin
        lx = (px / max(0.5, dpr)) - geo.x()
        ly = (py / max(0.5, dpr)) - geo.y()
        return QPointF(lx, ly)

    def _color_for_style(self, style: str) -> QColor:
        s = (style or "act").lower()
        if s == "guide":
            return QColor(52, 211, 153)   # emerald green
        if s in ("warning", "confirm", "danger"):
            return QColor(249, 115, 22)   # amber/orange warning
        if s == "error":
            return QColor(248, 113, 113)  # coral red
        return QColor(56, 189, 248)       # electric sky cyan

    def paintEvent(self, _event) -> None:  # noqa: N802, ANN001
        if not self._annotations:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)

        pulse = 0.5 + 0.5 * math.sin(self._phase)  # 0..1

        for ann in self._annotations:
            color = self._color_for_style(str(ann.get("style", "act")))
            caption = str(ann.get("caption") or "").strip()
            step_badge = str(ann.get("badge") or "").strip()
            show_arrow = bool(ann.get("arrow", True))

            bbox = ann.get("bbox")
            point = ann.get("point")

            target_center: QPointF | None = None
            label_anchor: QPointF | None = None

            if isinstance(bbox, (list, tuple)) and len(bbox) == 4:
                p1 = self._phys_to_local(bbox[0], bbox[1])
                p2 = self._phys_to_local(bbox[2], bbox[3])
                rect = QRectF(p1, p2).normalized()
                if rect.width() < 6:
                    rect.adjust(-12, 0, 12, 0)
                if rect.height() < 6:
                    rect.adjust(0, -12, 0, 12)

                # Outer soft glow ring
                glow_expand = 3.0 + 4.5 * pulse
                glow_rect = rect.adjusted(-glow_expand, -glow_expand, glow_expand, glow_expand)
                glow_color = QColor(color)
                glow_color.setAlpha(int(55 + 65 * pulse))
                p.setPen(QPen(glow_color, 4.0))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawRoundedRect(glow_rect, 10.0, 10.0)

                # Crisp highlight box
                fill_color = QColor(color)
                fill_color.setAlpha(int(26 + 22 * pulse))
                p.setPen(QPen(color, 2.6))
                p.setBrush(QBrush(fill_color))
                p.drawRoundedRect(rect, 8.0, 8.0)

                target_center = rect.center()
                label_anchor = QPointF(rect.left(), rect.top())

            elif isinstance(point, (list, tuple)) and len(point) == 2:
                c = self._phys_to_local(point[0], point[1])
                target_center = c
                label_anchor = QPointF(c.x() - 20, c.y() - 28)

                # Concentric ripple ring
                r_outer = 16.0 + 14.0 * pulse
                ring_color = QColor(color)
                ring_color.setAlpha(int(180 * (1.0 - 0.55 * pulse)))
                p.setPen(QPen(ring_color, 2.5))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawEllipse(c, r_outer, r_outer)

                inner_fill = QColor(color)
                inner_fill.setAlpha(90)
                p.setPen(QPen(color, 2.5))
                p.setBrush(inner_fill)
                p.drawEllipse(c, 9.0, 9.0)

            # Animated directional arrow pointing toward target
            if show_arrow and target_center is not None:
                # Choose an arrow start offset that stays comfortably inside the screen
                dx = -58.0 if target_center.x() > 130 else 58.0
                dy = -42.0 if target_center.y() > 140 else 42.0
                bounce = 6.0 * math.sin(self._phase)
                norm = math.hypot(dx, dy)
                ux, uy = dx / norm, dy / norm
                tip = QPointF(target_center.x() + ux * (14.0 + bounce), target_center.y() + uy * (14.0 + bounce))
                tail = QPointF(target_center.x() + dx + ux * bounce, target_center.y() + dy + uy * bounce)

                p.setPen(QPen(QColor(15, 23, 42, 210), 6.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                p.drawLine(tail, tip)
                p.setPen(QPen(color, 3.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                p.drawLine(tail, tip)

                # Arrowhead triangle
                angle = math.atan2(tip.y() - tail.y(), tip.x() - tail.x())
                head_len = 13.0
                a1 = angle + math.pi * 0.80
                a2 = angle - math.pi * 0.80
                poly = QPolygonF([
                    tip,
                    QPointF(tip.x() + head_len * math.cos(a1), tip.y() + head_len * math.sin(a1)),
                    QPointF(tip.x() + head_len * math.cos(a2), tip.y() + head_len * math.sin(a2)),
                ])
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(color)
                p.drawPolygon(poly)

            # Floating caption pill
            if (caption or step_badge) and label_anchor is not None:
                full_text = f"{step_badge}  {caption}".strip() if step_badge else caption
                font = QFont("Microsoft YaHei UI", 10, QFont.Weight.DemiBold)
                p.setFont(font)
                fm = p.fontMetrics()
                tw = fm.horizontalAdvance(full_text)
                th = fm.height()
                pill_w = tw + 22
                pill_h = th + 12

                px_x = max(14.0, min(self.width() - pill_w - 14.0, label_anchor.x()))
                px_y = label_anchor.y() - pill_h - 10.0
                if px_y < 86.0:  # Avoid colliding with top capsule
                    px_y = min(self.height() - pill_h - 14.0, label_anchor.y() + 44.0)

                pill_rect = QRectF(px_x, px_y, pill_w, pill_h)
                p.setPen(QPen(color, 1.5))
                p.setBrush(QColor(15, 23, 42, 236))
                p.drawRoundedRect(pill_rect, 9.0, 9.0)

                p.setPen(QColor(248, 250, 252))
                p.drawText(pill_rect, Qt.AlignmentFlag.AlignCenter, full_text)


class TopCapsule(QWidget):
    """Floating Dynamic-Island-style Skydive control capsule centered near the top of the screen."""

    def __init__(self, ipc: OverlayIPCClient, exclude_from_capture: bool = True) -> None:
        super().__init__(None)
        self.ipc = ipc
        self._exclude_from_capture = exclude_from_capture
        self._drag_offset: QPoint | None = None

        self._mode = "act"
        self._mic_mode = "vad"
        self._paused = False
        self._accent = "#38BDF8"

        self.setWindowTitle("WorkBuddy Skydive Capsule")
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)

        self._build_ui()
        self._position_top_center()

    def showEvent(self, event) -> None:  # noqa: N802, ANN001
        super().showEvent(event)
        if self._exclude_from_capture:
            set_hwnd_exclude_from_capture(int(self.winId()), True)

    def _position_top_center(self) -> None:
        self.adjustSize()
        screen = QApplication.primaryScreen()
        if screen is not None:
            geo = screen.availableGeometry()
            x = geo.x() + (geo.width() - self.width()) // 2
            y = geo.y() + 14
            self.move(x, y)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(6)

        self.card = QFrame(self)
        self.card.setObjectName("capsuleCard")
        card_layout = QVBoxLayout(self.card)
        card_layout.setContentsMargins(14, 9, 12, 9)
        card_layout.setSpacing(8)

        # Row 1: Main Skydive status & quick controls
        top_row = QHBoxLayout()
        top_row.setSpacing(8)

        self.dot_label = QLabel("●")
        self.dot_label.setFixedWidth(14)
        top_row.addWidget(self.dot_label)

        text_col = QVBoxLayout()
        text_col.setSpacing(1)
        self.status_label = QLabel("WorkBuddy Skydive · 待命")
        self.status_label.setObjectName("statusTitle")
        self.status_label.setMinimumWidth(220)
        self.status_label.setMaximumWidth(340)
        self.sub_label = QLabel("直接说话或点 💬 输入指令 · 双击 Esc 随时接管")
        self.sub_label.setObjectName("statusSub")
        self.sub_label.setMaximumWidth(340)
        text_col.addWidget(self.status_label)
        text_col.addWidget(self.sub_label)
        top_row.addLayout(text_col)

        self.audio_bars = AudioLevelBars(self.card)
        top_row.addWidget(self.audio_bars)

        self.mode_btn = QPushButton("🤖 代操")
        self.mode_btn.setObjectName("pillBtn")
        self.mode_btn.setToolTip("切换：自动代操模式 (Act) / 教学引导模式 (Guide)")
        self.mode_btn.clicked.connect(self._toggle_mode)
        top_row.addWidget(self.mode_btn)

        self.mic_btn = QPushButton("🎙 VAD")
        self.mic_btn.setObjectName("pillBtn")
        self.mic_btn.setToolTip("切换收音模式：自动监听(VAD) / 按住说话(PTT) / 静音")
        self.mic_btn.clicked.connect(self._cycle_mic_mode)
        top_row.addWidget(self.mic_btn)

        self.ptt_btn = QPushButton("按住说 (F8)")
        self.ptt_btn.setObjectName("pttBtn")
        self.ptt_btn.setVisible(False)
        self.ptt_btn.pressed.connect(lambda: self._emit_ui("ptt_state", pressed=True))
        self.ptt_btn.released.connect(lambda: self._emit_ui("ptt_state", pressed=False))
        top_row.addWidget(self.ptt_btn)

        self.text_toggle_btn = QPushButton("💬")
        self.text_toggle_btn.setObjectName("iconBtn")
        self.text_toggle_btn.setToolTip("展开文字输入框（备用指令/插话）")
        self.text_toggle_btn.clicked.connect(self._toggle_text_drawer)
        top_row.addWidget(self.text_toggle_btn)

        self.stop_btn = QPushButton("⏹ 急停")
        self.stop_btn.setObjectName("stopBtn")
        self.stop_btn.setToolTip("立即暂停 AI 操作并交还键鼠控制（快捷键：双击 Esc）")
        self.stop_btn.clicked.connect(self._on_stop_or_resume)
        top_row.addWidget(self.stop_btn)

        card_layout.addLayout(top_row)

        # Row 2 (collapsible): Text fallback / interrupt input drawer
        self.text_drawer = QFrame(self.card)
        self.text_drawer.setObjectName("subDrawer")
        self.text_drawer.setVisible(False)
        td_layout = QHBoxLayout(self.text_drawer)
        td_layout.setContentsMargins(8, 6, 8, 6)
        td_layout.setSpacing(6)
        self.text_input = QLineEdit(self.text_drawer)
        self.text_input.setObjectName("cmdInput")
        self.text_input.setPlaceholderText("输入指令或中途插话，回车发送（例如：切换教学模式 / 帮我点右上角导出）")
        self.text_input.returnPressed.connect(self._send_text_command)
        send_btn = QPushButton("发送")
        send_btn.setObjectName("sendBtn")
        send_btn.clicked.connect(self._send_text_command)
        td_layout.addWidget(self.text_input, 1)
        td_layout.addWidget(send_btn)
        card_layout.addWidget(self.text_drawer)

        # Row 3 (collapsible): High-risk confirmation drawer
        self.confirm_drawer = QFrame(self.card)
        self.confirm_drawer.setObjectName("confirmDrawer")
        self.confirm_drawer.setVisible(False)
        cd_layout = QHBoxLayout(self.confirm_drawer)
        cd_layout.setContentsMargins(10, 7, 10, 7)
        cd_layout.setSpacing(8)
        self.confirm_label = QLabel("⚠️ 高危操作待确认")
        self.confirm_label.setObjectName("confirmLabel")
        self.confirm_label.setWordWrap(True)
        self.approve_btn = QPushButton("✓ 确认执行")
        self.approve_btn.setObjectName("approveBtn")
        self.approve_btn.clicked.connect(lambda: self._emit_confirm(True))
        self.reject_btn = QPushButton("✕ 取消")
        self.reject_btn.setObjectName("rejectBtn")
        self.reject_btn.clicked.connect(lambda: self._emit_confirm(False))
        cd_layout.addWidget(self.confirm_label, 1)
        cd_layout.addWidget(self.approve_btn)
        cd_layout.addWidget(self.reject_btn)
        card_layout.addWidget(self.confirm_drawer)

        root.addWidget(self.card)
        self._apply_styles()

    def _apply_styles(self) -> None:
        self.setStyleSheet(
            f"""
            QFrame#capsuleCard {{
                background-color: rgba(15, 23, 42, 238);
                border: 1.5px solid {self._accent};
                border-radius: 16px;
            }}
            QLabel#statusTitle {{
                color: #F8FAFC;
                font-family: "Microsoft YaHei UI";
                font-size: 12px;
                font-weight: 600;
            }}
            QLabel#statusSub {{
                color: #94A3B8;
                font-family: "Microsoft YaHei UI";
                font-size: 10px;
            }}
            QPushButton#pillBtn, QPushButton#iconBtn {{
                background-color: rgba(30, 41, 59, 230);
                color: #E2E8F0;
                border: 1px solid rgba(148, 163, 184, 70);
                border-radius: 10px;
                padding: 5px 10px;
                font-family: "Microsoft YaHei UI";
                font-size: 11px;
                font-weight: 600;
            }}
            QPushButton#pillBtn:hover, QPushButton#iconBtn:hover {{
                background-color: rgba(51, 65, 85, 240);
                border-color: {self._accent};
            }}
            QPushButton#pttBtn {{
                background-color: rgba(14, 116, 144, 235);
                color: #F8FAFC;
                border: 1px solid #38BDF8;
                border-radius: 10px;
                padding: 5px 10px;
                font-family: "Microsoft YaHei UI";
                font-size: 11px;
                font-weight: 600;
            }}
            QPushButton#pttBtn:pressed {{
                background-color: #0284C7;
            }}
            QPushButton#stopBtn {{
                background-color: rgba(220, 38, 38, 220);
                color: #FFFFFF;
                border: 1px solid rgba(248, 113, 113, 180);
                border-radius: 10px;
                padding: 5px 11px;
                font-family: "Microsoft YaHei UI";
                font-size: 11px;
                font-weight: 700;
            }}
            QPushButton#stopBtn:hover {{
                background-color: rgba(239, 68, 68, 245);
            }}
            QFrame#subDrawer {{
                background-color: rgba(30, 41, 59, 195);
                border-radius: 10px;
            }}
            QLineEdit#cmdInput {{
                background-color: rgba(15, 23, 42, 220);
                color: #F8FAFC;
                border: 1px solid rgba(148, 163, 184, 80);
                border-radius: 8px;
                padding: 5px 8px;
                font-family: "Microsoft YaHei UI";
                font-size: 11px;
            }}
            QPushButton#sendBtn {{
                background-color: #0284C7;
                color: white;
                border: none;
                border-radius: 8px;
                padding: 5px 12px;
                font-family: "Microsoft YaHei UI";
                font-size: 11px;
                font-weight: 600;
            }}
            QFrame#confirmDrawer {{
                background-color: rgba(120, 53, 15, 225);
                border: 1px solid #F59E0B;
                border-radius: 10px;
            }}
            QLabel#confirmLabel {{
                color: #FEF3C7;
                font-family: "Microsoft YaHei UI";
                font-size: 11px;
                font-weight: 600;
            }}
            QPushButton#approveBtn {{
                background-color: #16A34A;
                color: white;
                border: none;
                border-radius: 8px;
                padding: 5px 12px;
                font-family: "Microsoft YaHei UI";
                font-size: 11px;
                font-weight: 700;
            }}
            QPushButton#rejectBtn {{
                background-color: #DC2626;
                color: white;
                border: none;
                border-radius: 8px;
                padding: 5px 12px;
                font-family: "Microsoft YaHei UI";
                font-size: 11px;
                font-weight: 700;
            }}
            """
        )
        self.dot_label.setStyleSheet(f"color: {self._accent}; font-size: 14px;")

    def _emit_ui(self, event_name: str, **kwargs: Any) -> None:
        payload = {"type": "ui_event", "event": event_name}
        payload.update(kwargs)
        self.ipc.send(payload)

    def _toggle_mode(self) -> None:
        new_mode = "guide" if self._mode == "act" else "act"
        self._emit_ui("set_mode", mode=new_mode)

    def _cycle_mic_mode(self) -> None:
        order = ["vad", "ptt", "muted"]
        idx = (order.index(self._mic_mode) + 1) % len(order) if self._mic_mode in order else 0
        self._emit_ui("set_mic_mode", mic_mode=order[idx])

    def _toggle_text_drawer(self) -> None:
        vis = not self.text_drawer.isVisible()
        self.text_drawer.setVisible(vis)
        self.adjustSize()
        if vis:
            self.activateWindow()
            self.text_input.setFocus()

    def _send_text_command(self) -> None:
        txt = self.text_input.text().strip()
        if not txt:
            return
        self.text_input.clear()
        self._emit_ui("user_text", text=txt)

    def _on_stop_or_resume(self) -> None:
        if self._paused:
            self._emit_ui("resume")
        else:
            self._emit_ui("emergency_stop")

    def _emit_confirm(self, approved: bool) -> None:
        self.confirm_drawer.setVisible(False)
        self.adjustSize()
        self._emit_ui("confirm_response", approved=approved)

    def apply_state(self, state: dict[str, Any]) -> None:
        self._mode = str(state.get("mode", self._mode))
        self._mic_mode = str(state.get("mic_mode", self._mic_mode))
        self._paused = bool(state.get("paused", False))
        status_text = str(state.get("status_text") or "WorkBuddy Skydive · 运行中")
        sub_text = str(state.get("sub_text") or "直接说话或点 💬 输入指令 · 双击 Esc 随时接管")
        pending_confirm = state.get("pending_confirm")

        self.status_label.setText(status_text)
        self.sub_label.setText(sub_text)

        if self._mode == "guide":
            self.mode_btn.setText("👆 教学")
        else:
            self.mode_btn.setText("🤖 代操")

        if self._mic_mode == "vad":
            self.mic_btn.setText("🎙 VAD")
            self.ptt_btn.setVisible(False)
            self.audio_bars.set_muted(False)
        elif self._mic_mode == "ptt":
            self.mic_btn.setText("⌨ PTT")
            self.ptt_btn.setVisible(True)
            self.audio_bars.set_muted(False)
        else:
            self.mic_btn.setText("🔇 静音")
            self.ptt_btn.setVisible(False)
            self.audio_bars.set_muted(True)

        if self._paused:
            self.stop_btn.setText("▶ 恢复")
            self._accent = "#F87171"
        elif pending_confirm:
            self.stop_btn.setText("⏹ 急停")
            self._accent = "#F59E0B"
        elif self._mode == "guide":
            self.stop_btn.setText("⏹ 急停")
            self._accent = "#34D399"
        else:
            self.stop_btn.setText("⏹ 急停")
            self._accent = "#38BDF8"

        if pending_confirm:
            summary = pending_confirm.get("summary") or "高危操作确认"
            reason = pending_confirm.get("reason") or ""
            self.confirm_label.setText(f"⚠️ {summary}（{reason}）— 点击按钮或说「确认 / 取消」")
            self.confirm_drawer.setVisible(True)
        else:
            self.confirm_drawer.setVisible(False)

        self._apply_styles()
        self.adjustSize()

    # Smooth dragging by mouse on empty capsule surface
    def mousePressEvent(self, event) -> None:  # noqa: N802, ANN001
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()

    def mouseMoveEvent(self, event) -> None:  # noqa: N802, ANN001
        if self._drag_offset is not None and (event.buttons() & Qt.MouseButton.LeftButton):
            self.move(event.globalPosition().toPoint() - self._drag_offset)
            event.accept()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802, ANN001
        self._drag_offset = None
        event.accept()


def main() -> int:
    parser = argparse.ArgumentParser(description="WorkBuddy Skydive PySide6 overlay process")
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--token", type=str, required=True)
    args = parser.parse_args()

    enable_per_monitor_dpi()
    exclude_capture = os.environ.get("SKYDIVE_EXCLUDE_CAPTURE", "1") != "0"

    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)

    ipc = OverlayIPCClient(args.port, args.token)
    if not ipc.start():
        return 1

    canvas = AnnotationCanvas(exclude_from_capture=exclude_capture)
    capsule = TopCapsule(ipc, exclude_from_capture=exclude_capture)

    def _on_message(msg: dict[str, Any]) -> None:
        mtype = msg.get("type")
        if mtype == "state_update":
            capsule.apply_state(msg)
        elif mtype == "annotations":
            canvas.set_annotations(msg.get("items") or [], ttl_sec=msg.get("ttl_sec"))
        elif mtype == "clear_annotations":
            canvas.clear_annotations()
        elif mtype == "audio_level":
            capsule.audio_bars.set_level(float(msg.get("level", 0.0)))
        elif mtype == "shutdown":
            ipc.close()
            canvas.close()
            capsule.close()
            app.quit()

    def _on_disconnected() -> None:
        canvas.close()
        capsule.close()
        app.quit()

    ipc.signals.message_received.connect(_on_message)
    ipc.signals.disconnected.connect(_on_disconnected)

    canvas.show()
    capsule.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
