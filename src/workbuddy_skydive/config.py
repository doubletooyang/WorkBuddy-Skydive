"""Configuration, paths, and runtime constants for workbuddy-skydive."""

from __future__ import annotations

import ctypes
import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

OperationMode = Literal["act", "guide"]
MicMode = Literal["vad", "ptt", "muted"]


def get_plugin_root() -> Path:
    """Resolve the plugin root directory."""
    for env_key in ("SKYDIVE_PLUGIN_ROOT", "CODEBUDDY_PLUGIN_ROOT", "WORKBUDDY_PLUGIN_ROOT"):
        val = os.environ.get(env_key)
        if val:
            p = Path(val).expanduser().resolve()
            if p.exists():
                return p
    # src/workbuddy_skydive/config.py -> repo root is 3 levels up
    return Path(__file__).resolve().parents[2]


def win_short_path(path: Path) -> str:
    """Return Windows 8.3 short path when available to avoid native C++ non-ASCII path bugs."""
    raw = str(path)
    if os.name != "nt":
        return raw
    try:
        raw.encode("ascii")
        return raw
    except UnicodeEncodeError:
        pass
    if not path.exists():
        return raw
    try:
        buf = ctypes.create_unicode_buffer(4096)
        length = ctypes.windll.kernel32.GetShortPathNameW(raw, buf, len(buf))
        if 0 < length < len(buf):
            return buf.value
    except Exception:
        pass
    return raw


@dataclass
class SkydiveConfig:
    plugin_root: Path = field(default_factory=get_plugin_root)
    default_mode: OperationMode = "act"
    mic_mode: MicMode = "vad"
    tts_enabled: bool = True
    confirm_high_risk: bool = True
    pre_action_highlight_ms: int = 450
    double_esc_window_ms: int = 480
    mouse_takeover_threshold_px: int = 55
    exclude_overlay_from_capture: bool = True
    max_som_elements: int = 60
    capture_max_width: int = 1440
    vad_threshold: float = 0.5
    vad_min_silence_sec: float = 0.55
    vad_min_speech_sec: float = 0.25
    asr_num_threads: int = 2
    sample_rate: int = 16000
    models_dir: Path | None = None

    def __post_init__(self) -> None:
        if self.models_dir is None:
            env_models = os.environ.get("SKYDIVE_MODELS_DIR")
            if env_models:
                self.models_dir = Path(env_models).expanduser().resolve()
            else:
                self.models_dir = self.plugin_root / "models"

    @property
    def runtime_dir(self) -> Path:
        d = self.plugin_root / ".runtime"
        d.mkdir(parents=True, exist_ok=True)
        return d

    @property
    def logs_dir(self) -> Path:
        d = self.plugin_root / "logs"
        d.mkdir(parents=True, exist_ok=True)
        return d

    @property
    def silero_vad_path(self) -> Path:
        assert self.models_dir is not None
        return self.models_dir / "silero_vad.onnx"

    @property
    def sensevoice_dir(self) -> Path:
        assert self.models_dir is not None
        # Support either int8 or standard archive folder name
        candidates = [
            self.models_dir / "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17",
            self.models_dir / "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17",
            self.models_dir / "sense-voice",
        ]
        for c in candidates:
            if c.exists():
                return c
        return candidates[0]

    @property
    def sensevoice_model_path(self) -> Path:
        d = self.sensevoice_dir
        for name in ("model.int8.onnx", "model.onnx"):
            p = d / name
            if p.exists():
                return p
        return d / "model.int8.onnx"

    @property
    def sensevoice_tokens_path(self) -> Path:
        return self.sensevoice_dir / "tokens.txt"

    @classmethod
    def load(cls, plugin_root: Path | None = None) -> "SkydiveConfig":
        root = plugin_root or get_plugin_root()
        cfg = cls(plugin_root=root)
        settings_file = root / "settings.json"
        if settings_file.exists():
            try:
                data = json.loads(settings_file.read_text(encoding="utf-8"))
                mapping = {
                    "defaultMode": "default_mode",
                    "micMode": "mic_mode",
                    "ttsEnabled": "tts_enabled",
                    "confirmHighRisk": "confirm_high_risk",
                    "preActionHighlightMs": "pre_action_highlight_ms",
                    "doubleEscWindowMs": "double_esc_window_ms",
                    "mouseTakeoverThresholdPx": "mouse_takeover_threshold_px",
                    "excludeOverlayFromCapture": "exclude_overlay_from_capture",
                    "maxSomElements": "max_som_elements",
                    "captureMaxWidth": "capture_max_width",
                }
                for json_key, attr in mapping.items():
                    if json_key in data:
                        setattr(cfg, attr, data[json_key])
            except Exception:
                pass
        if os.environ.get("SKYDIVE_EXCLUDE_CAPTURE") == "0":
            cfg.exclude_overlay_from_capture = False
        return cfg
