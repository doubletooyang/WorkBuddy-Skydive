"""Gracefully shut down any lingering overlay process on WorkBuddy SessionEnd hook."""

from __future__ import annotations

import json
import os
import signal
from pathlib import Path


def main() -> int:
    root = Path(__file__).resolve().parents[1]
    state_file = root / ".runtime" / "overlay_session.json"
    if not state_file.exists():
        return 0
    try:
        data = json.loads(state_file.read_text(encoding="utf-8"))
        pid = data.get("overlay_pid")
        if pid:
            try:
                os.kill(int(pid), signal.SIGTERM)
            except Exception:
                pass
    except Exception:
        pass
    finally:
        try:
            state_file.unlink(missing_ok=True)
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
