"""Download and verify offline Silero VAD and Sherpa-ONNX SenseVoice Int8 models."""

from __future__ import annotations

import argparse
import os
import shutil
import sys
import tarfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from workbuddy_skydive.config import SkydiveConfig, win_short_path  # noqa: E402

SILERO_VAD_URLS = [
    "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/silero_vad.onnx",
    "https://hf-mirror.com/csukuangfj/sherpa-onnx-vad/resolve/main/silero_vad.onnx",
]

SENSEVOICE_ARCHIVE_NAME = "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17.tar.bz2"
SENSEVOICE_DIR_NAME = "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17"
SENSEVOICE_ARCHIVE_URLS = [
    f"https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/{SENSEVOICE_ARCHIVE_NAME}",
    f"https://ghfast.top/https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/{SENSEVOICE_ARCHIVE_NAME}",
]
SENSEVOICE_DIRECT_FILE_MIRRORS = [
    "https://hf-mirror.com/csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17/resolve/main",
    "https://huggingface.co/csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17/resolve/main",
]


def _download_file(url: str, dest: Path, timeout: int = 30) -> bool:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    req = urllib.request.Request(url, headers={"User-Agent": "workbuddy-skydive/0.1"})
    try:
        print(f"Downloading: {url}", flush=True)
        with urllib.request.urlopen(req, timeout=timeout) as resp, open(tmp, "wb") as f:
            total = int(resp.headers.get("Content-Length") or 0)
            downloaded = 0
            last_pct = -1
            while True:
                buf = resp.read(256 * 1024)
                if not buf:
                    break
                f.write(buf)
                downloaded += len(buf)
                if total > 0:
                    pct = int(downloaded * 100 / total)
                    if pct >= last_pct + 10:
                        last_pct = pct
                        mb_done = downloaded / (1024 * 1024)
                        mb_tot = total / (1024 * 1024)
                        print(f"  {pct}% ({mb_done:.1f}/{mb_tot:.1f} MB)", flush=True)
        shutil.move(str(tmp), str(dest))
        print(f"Saved: {dest}", flush=True)
        return True
    except Exception as exc:
        print(f"  Failed ({url}): {exc}", flush=True)
        if tmp.exists():
            try:
                tmp.unlink()
            except Exception:
                pass
        return False


def ensure_silero_vad(models_dir: Path) -> bool:
    dest = models_dir / "silero_vad.onnx"
    if dest.exists() and dest.stat().st_size > 100_000:
        print(f"[OK] Silero VAD already exists: {dest}")
        return True
    for url in SILERO_VAD_URLS:
        if _download_file(url, dest, timeout=25):
            return True
    return False


def ensure_sensevoice(models_dir: Path, prefer_hf_mirror: bool = False) -> bool:
    target_dir = models_dir / SENSEVOICE_DIR_NAME
    model_file = target_dir / "model.int8.onnx"
    tokens_file = target_dir / "tokens.txt"
    if model_file.exists() and tokens_file.exists() and model_file.stat().st_size > 50_000_000:
        print(f"[OK] SenseVoice Int8 already exists: {target_dir}")
        return True

    def _try_direct_files() -> bool:
        for base in SENSEVOICE_DIRECT_FILE_MIRRORS:
            ok_tok = _download_file(f"{base}/tokens.txt", tokens_file, timeout=30)
            if not ok_tok:
                continue
            ok_mod = _download_file(f"{base}/model.int8.onnx", model_file, timeout=45)
            if ok_mod:
                return True
        return False

    def _try_archive() -> bool:
        archive_path = models_dir / SENSEVOICE_ARCHIVE_NAME
        for url in SENSEVOICE_ARCHIVE_URLS:
            if _download_file(url, archive_path, timeout=45):
                print(f"Extracting {archive_path} ...", flush=True)
                try:
                    with tarfile.open(archive_path, "r:bz2") as tar:
                        tar.extractall(path=models_dir)
                    archive_path.unlink(missing_ok=True)
                    if model_file.exists() and tokens_file.exists():
                        return True
                except Exception as exc:
                    print(f"  Extraction error: {exc}", flush=True)
        return False

    if prefer_hf_mirror:
        return _try_direct_files() or _try_archive()
    return _try_archive() or _try_direct_files()


def verify_models(cfg: SkydiveConfig) -> bool:
    import sherpa_onnx

    print("Verifying Sherpa-ONNX model loading...", flush=True)
    m = cfg.sensevoice_model_path
    t = cfg.sensevoice_tokens_path
    v = cfg.silero_vad_path
    for m_str, t_str in ((str(m), str(t)), (win_short_path(m), win_short_path(t))):
        try:
            _ = sherpa_onnx.OfflineRecognizer.from_sense_voice(
                model=m_str, tokens=t_str, num_threads=2, use_itn=True, language="auto", debug=False
            )
            print(f"[OK] SenseVoice loaded cleanly via path: {m_str}")
            break
        except Exception as exc:
            print(f"  Load attempt failed ({m_str}): {exc}")
    else:
        return False

    if v.exists():
        for v_str in (str(v), win_short_path(v)):
            try:
                vc = sherpa_onnx.VadModelConfig()
                vc.silero_vad.model = v_str
                vc.sample_rate = 16000
                _ = sherpa_onnx.VoiceActivityDetector(vc, buffer_size_in_seconds=10)
                print(f"[OK] Silero VAD loaded cleanly via path: {v_str}")
                break
            except Exception as exc:
                print(f"  VAD load attempt failed ({v_str}): {exc}")
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description="Download offline SenseVoice Int8 + Silero VAD models")
    parser.add_argument("--hf-mirror", action="store_true", help="Prefer HuggingFace / hf-mirror direct download")
    parser.add_argument("--vad-only", action="store_true", help="Only download silero_vad.onnx")
    args = parser.parse_args()

    cfg = SkydiveConfig.load()
    assert cfg.models_dir is not None
    cfg.models_dir.mkdir(parents=True, exist_ok=True)
    print(f"Models directory: {cfg.models_dir}")

    ok_vad = ensure_silero_vad(cfg.models_dir)
    if args.vad_only:
        return 0 if ok_vad else 1

    ok_sv = ensure_sensevoice(cfg.models_dir, prefer_hf_mirror=args.hf_mirror)
    if not (ok_vad and ok_sv):
        print("Model download incomplete. You can retry with --hf-mirror.", file=sys.stderr)
        return 1

    ok_verify = verify_models(cfg)
    return 0 if ok_verify else 1


if __name__ == "__main__":
    raise SystemExit(main())
