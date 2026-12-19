"""Offline CPU voice engine: Silero VAD + Sherpa-ONNX SenseVoice ASR + Windows SAPI5 TTS."""

from __future__ import annotations

import logging
import queue
import re
import threading
import time
from typing import Callable

import numpy as np

from .config import MicMode, SkydiveConfig, win_short_path

logger = logging.getLogger("workbuddy_skydive.voice")

_SENSEVOICE_TAG_RE = re.compile(r"<\|[^|]+\|>")


def clean_asr_text(raw: str) -> str:
    """Remove any residual SenseVoice metadata tags and excess whitespace."""
    text = _SENSEVOICE_TAG_RE.sub("", raw or "")
    return re.sub(r"\s+", " ", text).strip()


class LocalTTSEngine:
    """Dedicated-thread offline Windows SAPI5 TTS with anti-queue-buildup & echo-guard callback."""

    def __init__(
        self,
        enabled: bool = True,
        on_speaking_change: Callable[[bool], None] | None = None,
    ) -> None:
        self.enabled = enabled
        self._on_speaking_change = on_speaking_change
        self._queue: queue.Queue[str | None] = queue.Queue()
        self._stop_event = threading.Event()
        self._is_speaking = False
        self._thread: threading.Thread | None = None

    @property
    def is_speaking(self) -> bool:
        return self._is_speaking

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._worker, name="skydive-tts", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        self.clear_pending()
        self._queue.put(None)
        if self._thread is not None:
            self._thread.join(timeout=1.5)
            self._thread = None

    def clear_pending(self) -> None:
        while True:
            try:
                self._queue.get_nowait()
            except queue.Empty:
                break

    def speak(self, text: str, interrupt_pending: bool = True) -> None:
        if not self.enabled or not text or not text.strip():
            return
        if self._thread is None or not self._thread.is_alive():
            self.start()
        if interrupt_pending:
            self.clear_pending()
        self._queue.put(text.strip()[:160])

    def _set_speaking(self, val: bool) -> None:
        self._is_speaking = val
        if self._on_speaking_change is not None:
            try:
                self._on_speaking_change(val)
            except Exception:
                pass

    def _worker(self) -> None:
        com_inited = False
        try:
            import pythoncom  # type: ignore

            pythoncom.CoInitialize()
            com_inited = True
        except Exception:
            pass

        engine = None
        try:
            import pyttsx3

            engine = pyttsx3.init()
            engine.setProperty("rate", 195)
            # Prefer a Chinese voice if available on Windows
            try:
                voices = engine.getProperty("voices") or []
                for v in voices:
                    name = (getattr(v, "name", "") or "").lower()
                    vid = (getattr(v, "id", "") or "").lower()
                    if "huihui" in name or "xiaoxiao" in name or "zh" in vid or "chinese" in name:
                        engine.setProperty("voice", v.id)
                        break
            except Exception:
                pass
        except Exception as exc:
            logger.warning("Local TTS unavailable: %s", exc)
            engine = None

        while not self._stop_event.is_set():
            try:
                text = self._queue.get(timeout=0.25)
            except queue.Empty:
                continue
            if text is None or self._stop_event.is_set():
                break
            if engine is None:
                continue
            self._set_speaking(True)
            try:
                engine.say(text)
                engine.runAndWait()
            except Exception as exc:
                logger.debug("TTS speak error: %s", exc)
            finally:
                # Brief tail guard so room echo fades before mic resumes VAD
                time.sleep(0.22)
                self._set_speaking(False)

        if engine is not None:
            try:
                engine.stop()
            except Exception:
                pass
        if com_inited:
            try:
                import pythoncom  # type: ignore

                pythoncom.CoUninitialize()
            except Exception:
                pass


class OfflineVoiceEngine:
    """Real-time microphone capture + Silero VAD + Sherpa-ONNX SenseVoice ASR + PTT support."""

    def __init__(
        self,
        config: SkydiveConfig,
        on_utterance: Callable[[str], None] | None = None,
        on_level: Callable[[float], None] | None = None,
        on_status: Callable[[str], None] | None = None,
    ) -> None:
        self.config = config
        self.on_utterance = on_utterance
        self.on_level = on_level
        self.on_status = on_status

        self._mic_mode: MicMode = config.mic_mode
        self._ptt_active = False
        self._tts_muted = False
        self._running = False
        self._audio_queue: queue.Queue[np.ndarray] = queue.Queue(maxsize=120)
        self._stream = None
        self._proc_thread: threading.Thread | None = None

        self._recognizer = None
        self._vad = None
        self._models_ready = False
        self._vad_ready = False
        self._init_error: str = ""
        self._last_level_emit = 0.0
        self._ptt_buffer: list[np.ndarray] = []
        self._lock = threading.Lock()

    @property
    def models_ready(self) -> bool:
        return self._models_ready

    @property
    def vad_ready(self) -> bool:
        return self._vad_ready

    @property
    def init_error(self) -> str:
        return self._init_error

    @property
    def mic_mode(self) -> MicMode:
        return self._mic_mode

    def set_mic_mode(self, mode: MicMode) -> None:
        with self._lock:
            self._mic_mode = mode
            self._ptt_active = False
            self._ptt_buffer.clear()
            if self._vad is not None:
                try:
                    self._vad.reset()
                except Exception:
                    pass
        logger.info("Voice mic_mode switched to %s", mode)

    def set_ptt_pressed(self, pressed: bool) -> None:
        to_decode: np.ndarray | None = None
        with self._lock:
            if pressed:
                self._ptt_active = True
                self._ptt_buffer.clear()
            else:
                was_active = self._ptt_active
                self._ptt_active = False
                if was_active and self._ptt_buffer:
                    to_decode = np.concatenate(self._ptt_buffer, axis=0)
                    self._ptt_buffer.clear()
        if to_decode is not None and len(to_decode) >= int(self.config.sample_rate * 0.2):
            threading.Thread(
                target=self._decode_and_emit,
                args=(to_decode,),
                daemon=True,
                name="skydive-ptt-decode",
            ).start()

    def set_tts_speaking(self, speaking: bool) -> None:
        with self._lock:
            self._tts_muted = speaking
            if speaking and self._vad is not None:
                try:
                    self._vad.reset()
                except Exception:
                    pass

    def load_models(self) -> tuple[bool, str]:
        """Load Sherpa-ONNX SenseVoice ASR and Silero VAD from local models/ directory."""
        try:
            import sherpa_onnx
        except Exception as exc:
            self._init_error = f"sherpa-onnx 未安装或加载失败: {exc}"
            return False, self._init_error

        model_path = self.config.sensevoice_model_path
        tokens_path = self.config.sensevoice_tokens_path
        vad_path = self.config.silero_vad_path

        if not model_path.exists() or not tokens_path.exists():
            self._init_error = (
                "离线语音模型尚未下载。请运行 scripts/setup_models.py 下载 SenseVoice 与 Silero VAD 模型。"
            )
            self._models_ready = False
            return False, self._init_error

        # Try original UTF-8 path first, then Windows 8.3 short path fallback for non-ASCII usernames
        last_exc: Exception | None = None
        for m_str, t_str in (
            (str(model_path), str(tokens_path)),
            (win_short_path(model_path), win_short_path(tokens_path)),
        ):
            try:
                self._recognizer = sherpa_onnx.OfflineRecognizer.from_sense_voice(
                    model=m_str,
                    tokens=t_str,
                    num_threads=self.config.asr_num_threads,
                    use_itn=True,
                    language="auto",
                    debug=False,
                )
                self._models_ready = True
                last_exc = None
                break
            except Exception as exc:
                last_exc = exc

        if not self._models_ready:
            self._init_error = f"SenseVoice 模型初始化失败: {last_exc}"
            return False, self._init_error

        if vad_path.exists():
            for v_str in (str(vad_path), win_short_path(vad_path)):
                try:
                    vad_cfg = sherpa_onnx.VadModelConfig()
                    vad_cfg.silero_vad.model = v_str
                    vad_cfg.silero_vad.threshold = self.config.vad_threshold
                    vad_cfg.silero_vad.min_silence_duration = self.config.vad_min_silence_sec
                    vad_cfg.silero_vad.min_speech_duration = self.config.vad_min_speech_sec
                    vad_cfg.silero_vad.window_size = 512
                    vad_cfg.sample_rate = self.config.sample_rate
                    vad_cfg.num_threads = 1
                    self._vad = sherpa_onnx.VoiceActivityDetector(vad_cfg, buffer_size_in_seconds=30)
                    self._vad_ready = True
                    break
                except Exception as exc:
                    logger.warning("Silero VAD init attempt failed (%s): %s", v_str, exc)

        self._init_error = ""
        msg = "SenseVoice + Silero VAD 已就绪" if self._vad_ready else "SenseVoice 已就绪（能量 VAD 兜底）"
        logger.info(msg)
        return True, msg

    def transcribe_waveform(self, samples: np.ndarray, sample_rate: int = 16000) -> str:
        """Synchronously transcribe a float32 mono waveform using SenseVoice."""
        if self._recognizer is None:
            return ""
        audio = np.asarray(samples, dtype=np.float32).reshape(-1)
        if audio.size < int(sample_rate * 0.15):
            return ""
        stream = self._recognizer.create_stream()
        stream.accept_waveform(sample_rate, audio)
        decode_fn = getattr(self._recognizer, "decode_stream", None) or getattr(self._recognizer, "decode")
        decode_fn(stream)
        return clean_asr_text(getattr(stream.result, "text", ""))

    def start(self) -> tuple[bool, str]:
        """Start microphone stream and background VAD/ASR processing loop."""
        if self._running:
            return True, "Voice engine already running"

        if not self._models_ready:
            self.load_models()

        try:
            import sounddevice as sd
        except Exception as exc:
            self._init_error = f"sounddevice 不可用: {exc}"
            return False, self._init_error

        self._running = True
        try:
            self._stream = sd.InputStream(
                samplerate=self.config.sample_rate,
                channels=1,
                dtype="float32",
                blocksize=512,
                callback=self._audio_callback,
            )
            self._stream.start()
        except Exception as exc:
            self._running = False
            self._init_error = f"无法打开麦克风: {exc}"
            logger.warning(self._init_error)
            return False, self._init_error

        self._proc_thread = threading.Thread(target=self._process_loop, name="skydive-asr", daemon=True)
        self._proc_thread.start()

        if self._models_ready:
            return True, "麦克风与离线语音识别已启动"
        return True, f"麦克风已开启（仅音量检测）— {self._init_error}"

    def stop(self) -> None:
        self._running = False
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:
                pass
            self._stream = None
        if self._proc_thread is not None:
            self._proc_thread.join(timeout=1.5)
            self._proc_thread = None

    def _audio_callback(self, indata: np.ndarray, frames: int, time_info, status) -> None:  # noqa: ANN001
        if not self._running:
            return
        chunk = indata[:, 0].copy()
        now = time.monotonic()
        if self.on_level is not None and (now - self._last_level_emit) >= 0.065:
            self._last_level_emit = now
            rms = float(np.sqrt(np.mean(chunk * chunk)) + 1e-8)
            # Map typical mic RMS (0.003..0.15) into 0..1
            level = 0.0 if (self._mic_mode == "muted" or self._tts_muted) else min(1.0, max(0.0, (rms - 0.004) / 0.10))
            try:
                self.on_level(level)
            except Exception:
                pass
        try:
            self._audio_queue.put_nowait(chunk)
        except queue.Full:
            pass

    def _decode_and_emit(self, samples: np.ndarray) -> None:
        if not self._models_ready:
            return
        t0 = time.monotonic()
        text = self.transcribe_waveform(samples, self.config.sample_rate)
        dt = (time.monotonic() - t0) * 1000.0
        if text:
            logger.info("ASR (%.0fms): %s", dt, text)
            if self.on_utterance is not None:
                try:
                    self.on_utterance(text)
                except Exception as exc:
                    logger.exception("on_utterance error: %s", exc)

    def _process_loop(self) -> None:
        # Energy VAD fallback state when silero_vad.onnx is missing
        energy_buf: list[np.ndarray] = []
        energy_speaking = False
        silence_chunks = 0
        speech_chunks = 0
        max_silence_chunks = int(self.config.vad_min_silence_sec * self.config.sample_rate / 512)
        min_speech_chunks = int(self.config.vad_min_speech_sec * self.config.sample_rate / 512)

        while self._running:
            try:
                chunk = self._audio_queue.get(timeout=0.15)
            except queue.Empty:
                continue

            with self._lock:
                mode = self._mic_mode
                tts_muted = self._tts_muted
                ptt_active = self._ptt_active

            if mode == "muted" or tts_muted:
                energy_buf.clear()
                energy_speaking = False
                continue

            if mode == "ptt":
                if ptt_active:
                    with self._lock:
                        self._ptt_buffer.append(chunk)
                continue

            # mode == "vad"
            if not self._models_ready:
                continue

            if self._vad is not None:
                try:
                    self._vad.accept_waveform(chunk)
                    while not self._vad.empty():
                        seg = self._vad.front
                        samples = np.asarray(seg.samples, dtype=np.float32)
                        self._vad.pop()
                        self._decode_and_emit(samples)
                except Exception as exc:
                    logger.debug("Silero VAD loop error: %s", exc)
            else:
                # Simple RMS energy VAD fallback
                rms = float(np.sqrt(np.mean(chunk * chunk)))
                if rms >= 0.018:
                    energy_buf.append(chunk)
                    speech_chunks += 1
                    silence_chunks = 0
                    energy_speaking = True
                elif energy_speaking:
                    energy_buf.append(chunk)
                    silence_chunks += 1
                    if silence_chunks >= max_silence_chunks:
                        if speech_chunks >= min_speech_chunks:
                            audio = np.concatenate(energy_buf, axis=0)
                            self._decode_and_emit(audio)
                        energy_buf.clear()
                        energy_speaking = False
                        speech_chunks = 0
                        silence_chunks = 0
