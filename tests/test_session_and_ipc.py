"""Integration tests for SkydiveController, voice confirmation/steering, and offline SenseVoice ASR."""

from __future__ import annotations

import threading
import time
import wave

import numpy as np

from workbuddy_skydive.config import SkydiveConfig
from workbuddy_skydive.session_state import SkydiveController
from workbuddy_skydive.voice import OfflineVoiceEngine


def test_controller_guide_mode_and_steering() -> None:
    cfg = SkydiveConfig.load()
    cfg.tts_enabled = False
    cfg.pre_action_highlight_ms = 50
    ctrl = SkydiveController(cfg)
    ctrl.start_session(mode="guide", mic_mode="muted", tts_enabled=False, launch_overlay=False, enable_voice=False)
    try:
        res = ctrl.perform_action(action_type="click", x=200, y=200, step_caption="教学指引测试")
        assert res["ok"] is True
        assert res["executed"] is False
        assert res["mode"] == "guide"

        # Voice mode switch
        ctrl.handle_user_utterance("切换到代操模式", source="voice")
        assert ctrl.mode == "act"

        # Mid-task steering interrupts next action before execution
        ctrl.handle_user_utterance("等下别点了改打开计算器", source="voice")
        # This utterance is >10 chars and contains "别点" or new command; handle appropriately
        # Queue a clean steering command
        ctrl.resume()
        ctrl.drain_events()
        ctrl.handle_user_utterance("改去打开记事本", source="voice")
        steered = ctrl.perform_action(action_type="click", x=200, y=200, step_caption="旧步骤")
        assert steered["executed"] is False
        assert steered["status"] == "steered_by_user"
        assert any(e["text"] == "改去打开记事本" for e in steered["pending_user_events"])
    finally:
        ctrl.stop_session()


def test_high_risk_voice_confirmation_cancel() -> None:
    cfg = SkydiveConfig.load()
    cfg.tts_enabled = False
    cfg.pre_action_highlight_ms = 50
    ctrl = SkydiveController(cfg)
    ctrl.start_session(mode="act", mic_mode="muted", tts_enabled=False, launch_overlay=False, enable_voice=False)
    try:
        def _voice_reject() -> None:
            time.sleep(0.25)
            ctrl.handle_user_utterance("取消", source="voice")

        t = threading.Thread(target=_voice_reject, daemon=True)
        t.start()
        res = ctrl.perform_action(
            action_type="click",
            x=300,
            y=300,
            step_caption="点击「立即支付」按钮",
            confirm_timeout_sec=5.0,
        )
        t.join(timeout=2.0)
        assert res["executed"] is False
        assert res["status"] == "confirmation_rejected"
    finally:
        ctrl.stop_session()


def test_offline_sensevoice_transcribes_bundled_zh_wav() -> None:
    cfg = SkydiveConfig.load()
    wav_path = cfg.sensevoice_dir / "test_wavs" / "zh.wav"
    if not wav_path.exists():
        return  # Skip gracefully if models haven't been downloaded

    engine = OfflineVoiceEngine(cfg)
    ok, msg = engine.load_models()
    assert ok, f"SenseVoice failed to load: {msg}"

    with wave.open(str(wav_path), "rb") as wf:
        sr = wf.getframerate()
        raw = wf.readframes(wf.getnframes())
        samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0

    text = engine.transcribe_waveform(samples, sample_rate=sr)
    assert len(text) >= 4, f"Expected recognized Chinese text, got: {text!r}"
