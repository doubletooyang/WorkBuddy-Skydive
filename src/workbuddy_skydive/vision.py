"""Screen capture, Windows UI Automation (UIA) element extraction, and Set-of-Mark (SoM) rendering."""

from __future__ import annotations

import io
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any

import mss
from PIL import Image, ImageDraw, ImageFont

from .dpi import enable_per_monitor_dpi

try:
    import ctypes
    from ctypes import wintypes
except Exception:  # pragma: no cover
    ctypes = None  # type: ignore
    wintypes = None  # type: ignore

_INTERACTIVE_CONTROL_TYPES = {
    "ButtonControl",
    "EditControl",
    "MenuItemControl",
    "TabItemControl",
    "HyperlinkControl",
    "CheckBoxControl",
    "RadioButtonControl",
    "ComboBoxControl",
    "ListItemControl",
    "TreeItemControl",
    "SliderControl",
    "SplitButtonControl",
    "DataItemControl",
    "DocumentControl",
    "ThumbControl",
}

_SOM_PALETTE = [
    (255, 69, 58),    # coral red
    (10, 132, 255),   # vivid blue
    (48, 209, 88),    # green
    (255, 159, 10),   # amber
    (191, 90, 242),   # purple
    (100, 210, 255),  # cyan
]


@dataclass
class UIElement:
    id: int
    name: str
    control_type: str
    bbox: tuple[int, int, int, int]  # (left, top, right, bottom) physical pixels
    window_title: str = ""
    is_enabled: bool = True
    value_preview: str = ""

    @property
    def center(self) -> tuple[int, int]:
        l, t, r, b = self.bbox
        return ((l + r) // 2, (t + b) // 2)

    @property
    def width(self) -> int:
        return max(0, self.bbox[2] - self.bbox[0])

    @property
    def height(self) -> int:
        return max(0, self.bbox[3] - self.bbox[1])

    def to_dict(self) -> dict[str, Any]:
        cx, cy = self.center
        return {
            "id": self.id,
            "name": self.name,
            "control_type": self.control_type,
            "bbox": list(self.bbox),
            "center": [cx, cy],
            "window_title": self.window_title,
            "is_enabled": self.is_enabled,
            "value_preview": self.value_preview,
        }


@dataclass
class ScreenObservation:
    timestamp: float
    monitor_bounds: tuple[int, int, int, int]  # (left, top, width, height) physical pixels
    image_size: tuple[int, int]                # (w, h) of returned JPEG image
    scale_x: float
    scale_y: float
    active_window_title: str
    active_window_class: str
    cursor_pos: tuple[int, int]
    elements: list[UIElement] = field(default_factory=list)
    image_jpeg_bytes: bytes = b""
    open_windows: list[str] = field(default_factory=list)

    def get_element(self, element_id: int) -> UIElement | None:
        for el in self.elements:
            if el.id == element_id:
                return el
        return None

    def image_to_physical(self, img_x: int, img_y: int) -> tuple[int, int]:
        left, top, _, _ = self.monitor_bounds
        return (int(round(left + img_x * self.scale_x)), int(round(top + img_y * self.scale_y)))

    def som_summary_text(self) -> str:
        lines = [
            f"Active Window: {self.active_window_title or '(Desktop)'} [{self.active_window_class}]",
            f"Physical Monitor: left={self.monitor_bounds[0]}, top={self.monitor_bounds[1]}, "
            f"size={self.monitor_bounds[2]}x{self.monitor_bounds[3]} | "
            f"Image Size: {self.image_size[0]}x{self.image_size[1]}",
            f"Cursor: {self.cursor_pos}",
        ]
        if self.open_windows:
            lines.append("Visible Windows: " + " | ".join(self.open_windows[:10]))
        if self.elements:
            lines.append(f"Interactive UI Elements ({len(self.elements)} labeled with [id] on screenshot):")
            for el in self.elements:
                short_type = el.control_type.replace("Control", "")
                cx, cy = el.center
                val_part = f" val={el.value_preview!r}" if el.value_preview else ""
                lines.append(f"  [{el.id}] {short_type} {el.name!r}{val_part} @({cx},{cy}) box={list(el.bbox)}")
        else:
            lines.append("Interactive UI Elements: (none extracted via UIA; use visual coordinates)")
        return "\n".join(lines)


def get_cursor_physical() -> tuple[int, int]:
    enable_per_monitor_dpi()
    if ctypes is None:
        return (0, 0)
    try:
        pt = wintypes.POINT()
        if ctypes.windll.user32.GetCursorPos(ctypes.byref(pt)):
            return (int(pt.x), int(pt.y))
    except Exception:
        pass
    return (0, 0)


def get_foreground_window_info() -> tuple[int, str, str]:
    """Return (hwnd, title, class_name) of the current foreground window."""
    if ctypes is None:
        return (0, "", "")
    try:
        user32 = ctypes.windll.user32
        hwnd = int(user32.GetForegroundWindow())
        if not hwnd:
            return (0, "", "")
        title_buf = ctypes.create_unicode_buffer(512)
        user32.GetWindowTextW(hwnd, title_buf, 512)
        cls_buf = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, cls_buf, 256)
        return (hwnd, title_buf.value.strip(), cls_buf.value.strip())
    except Exception:
        return (0, "", "")


def list_visible_windows(limit: int = 20) -> list[dict[str, Any]]:
    """List visible top-level non-empty Windows application windows."""
    if ctypes is None:
        return []
    user32 = ctypes.windll.user32
    results: list[dict[str, Any]] = []

    WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)

    def _callback(hwnd: int, _lparam: int) -> bool:
        if len(results) >= limit:
            return False
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        title = buf.value.strip()
        if not title or title in ("Program Manager", "WorkBuddy Skydive Overlay", "WorkBuddy Skydive Capsule"):
            return True
        cls_buf = ctypes.create_unicode_buffer(128)
        user32.GetClassNameW(hwnd, cls_buf, 128)
        rect = wintypes.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(rect))
        if rect.right - rect.left < 40 or rect.bottom - rect.top < 30:
            return True
        results.append({
            "hwnd": int(hwnd),
            "title": title,
            "class_name": cls_buf.value.strip(),
            "bbox": [rect.left, rect.top, rect.right, rect.bottom],
        })
        return True

    try:
        user32.EnumWindows(WNDENUMPROC(_callback), 0)
    except Exception:
        pass
    return results


def extract_uia_elements(
    monitor_bounds: tuple[int, int, int, int],
    max_elements: int = 60,
    time_budget_sec: float = 0.85,
) -> list[UIElement]:
    """Extract clickable/interactive UI controls from the foreground window via Windows UIA."""
    try:
        import uiautomation as auto
    except Exception:
        return []

    mon_left, mon_top, mon_w, mon_h = monitor_bounds
    mon_right = mon_left + mon_w
    mon_bottom = mon_top + mon_h

    deadline = time.monotonic() + time_budget_sec
    elements: list[UIElement] = []
    seen_centers: list[tuple[int, int, str]] = []

    try:
        with auto.UIAutomationInitializerInThread(debug=False):
            fg = auto.GetForegroundControl()
            if fg is None:
                return []
            fg_title = (getattr(fg, "Name", "") or "").strip()

            queue: deque[tuple[Any, int]] = deque([(fg, 0)])
            visited = 0
            max_nodes = 450

            while queue and len(elements) < max_elements and visited < max_nodes:
                if time.monotonic() > deadline:
                    break
                ctrl, depth = queue.popleft()
                visited += 1
                if depth > 10:
                    continue

                try:
                    if ctrl.IsOffscreen:
                        continue
                    rect = ctrl.BoundingRectangle
                except Exception:
                    continue

                if rect is None:
                    continue
                l, t, r, b = int(rect.left), int(rect.top), int(rect.right), int(rect.bottom)
                w, h = r - l, b - t
                if w < 10 or h < 10:
                    continue
                # Clamp check against monitor
                if r <= mon_left or l >= mon_right or b <= mon_top or t >= mon_bottom:
                    continue

                ctype = getattr(ctrl, "ControlTypeName", "") or ""
                name = (getattr(ctrl, "Name", "") or "").strip()
                is_enabled = True
                try:
                    is_enabled = bool(ctrl.IsEnabled)
                except Exception:
                    pass

                # Decide whether to record this element
                if depth > 0 and ctype in _INTERACTIVE_CONTROL_TYPES and is_enabled:
                    # Skip massive container panes/lists that cover almost the whole screen
                    if not (w > mon_w * 0.85 and h > mon_h * 0.85):
                        cx, cy = (l + r) // 2, (t + b) // 2
                        duplicate = any(
                            abs(cx - sx) <= 8 and abs(cy - sy) <= 8 and st == ctype
                            for sx, sy, st in seen_centers
                        )
                        if not duplicate and (name or ctype in ("EditControl", "ComboBoxControl", "SliderControl")):
                            val_preview = ""
                            if ctype in ("EditControl", "ComboBoxControl"):
                                try:
                                    if getattr(ctrl, "IsPassword", False):
                                        val_preview = "[REDACTED]"
                                    else:
                                        vp = ctrl.GetValuePattern()
                                        if vp and vp.Value:
                                            val_preview = str(vp.Value)[:40]
                                except Exception:
                                    pass
                            elements.append(
                                UIElement(
                                    id=len(elements) + 1,
                                    name=name[:60] if name else ctype.replace("Control", ""),
                                    control_type=ctype,
                                    bbox=(
                                        max(mon_left, l),
                                        max(mon_top, t),
                                        min(mon_right, r),
                                        min(mon_bottom, b),
                                    ),
                                    window_title=fg_title,
                                    is_enabled=is_enabled,
                                    value_preview=val_preview,
                                )
                            )
                            seen_centers.append((cx, cy, ctype))

                # Enqueue children
                if depth < 10 and time.monotonic() < deadline:
                    try:
                        children = ctrl.GetChildren()
                        for ch in children[:40]:
                            queue.append((ch, depth + 1))
                    except Exception:
                        pass
    except Exception:
        return elements

    return elements


def render_som_overlay_on_image(
    image: Image.Image,
    elements: list[UIElement],
    monitor_bounds: tuple[int, int, int, int],
) -> Image.Image:
    """Draw crisp Set-of-Mark numbered boxes onto a PIL image for multimodal LLM grounding."""
    if not elements:
        return image
    out = image.copy()
    draw = ImageDraw.Draw(out)
    mon_left, mon_top, mon_w, mon_h = monitor_bounds
    img_w, img_h = out.size
    sx = img_w / max(1, mon_w)
    sy = img_h / max(1, mon_h)

    try:
        font = ImageFont.truetype("segoeui.ttf", 13)
    except Exception:
        font = ImageFont.load_default()

    for idx, el in enumerate(elements):
        color = _SOM_PALETTE[idx % len(_SOM_PALETTE)]
        l, t, r, b = el.bbox
        x1 = int(round((l - mon_left) * sx))
        y1 = int(round((t - mon_top) * sy))
        x2 = int(round((r - mon_left) * sx))
        y2 = int(round((b - mon_top) * sy))
        if x2 <= x1 or y2 <= y1:
            continue

        draw.rectangle([x1, y1, x2, y2], outline=color, width=2)
        label = str(el.id)
        tb = draw.textbbox((0, 0), label, font=font)
        tw = tb[2] - tb[0]
        th = tb[3] - tb[1]
        pad_x, pad_y = 4, 2
        bx1 = max(0, min(img_w - tw - 2 * pad_x - 1, x1))
        by1 = max(0, y1 - th - 2 * pad_y)
        bx2 = bx1 + tw + 2 * pad_x
        by2 = by1 + th + 2 * pad_y
        draw.rectangle([bx1, by1, bx2, by2], fill=color)
        draw.text((bx1 + pad_x, by1 + pad_y - 1), label, fill=(255, 255, 255), font=font)

    return out


def capture_screen_observation(
    monitor_index: int = 1,
    max_width: int = 1440,
    include_uia: bool = True,
    draw_som: bool = True,
    max_som_elements: int = 60,
    jpeg_quality: int = 78,
) -> ScreenObservation:
    """Capture desktop screenshot, extract foreground UIA controls, and render SoM markers."""
    enable_per_monitor_dpi()
    ts = time.time()

    mss_cls = getattr(mss, "MSS", mss.mss)
    with mss_cls() as sct:
        monitors = sct.monitors
        idx = monitor_index if 0 <= monitor_index < len(monitors) else 1
        mon = monitors[idx]
        mon_bounds = (int(mon["left"]), int(mon["top"]), int(mon["width"]), int(mon["height"]))
        raw = sct.grab(mon)
        img = Image.frombytes("RGB", raw.size, raw.rgb)

    orig_w, orig_h = img.size
    if orig_w > max_width:
        ratio = max_width / float(orig_w)
        new_size = (max_width, max(1, int(round(orig_h * ratio))))
        img = img.resize(new_size, Image.Resampling.LANCZOS)

    img_w, img_h = img.size
    scale_x = mon_bounds[2] / float(max(1, img_w))
    scale_y = mon_bounds[3] / float(max(1, img_h))

    _, fg_title, fg_cls = get_foreground_window_info()
    cursor = get_cursor_physical()
    open_wins = [w["title"] for w in list_visible_windows(limit=12)]

    elements: list[UIElement] = []
    if include_uia:
        elements = extract_uia_elements(mon_bounds, max_elements=max_som_elements)

    rendered = render_som_overlay_on_image(img, elements, mon_bounds) if (draw_som and elements) else img

    buf = io.BytesIO()
    rendered.save(buf, format="JPEG", quality=jpeg_quality, optimize=True)

    return ScreenObservation(
        timestamp=ts,
        monitor_bounds=mon_bounds,
        image_size=(img_w, img_h),
        scale_x=scale_x,
        scale_y=scale_y,
        active_window_title=fg_title,
        active_window_class=fg_cls,
        cursor_pos=cursor,
        elements=elements,
        image_jpeg_bytes=buf.getvalue(),
        open_windows=open_wins,
    )
