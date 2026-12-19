"""Bidirectional localhost JSON-line TCP bridge between MCP server/controller and PySide6 overlay."""

from __future__ import annotations

import json
import logging
import os
import secrets
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable

from .config import SkydiveConfig

logger = logging.getLogger("workbuddy_skydive.ipc")


class OverlayBridgeServer:
    """Hosts a localhost JSON-line TCP server and manages the PySide6 overlay child process."""

    def __init__(
        self,
        config: SkydiveConfig,
        on_ui_event: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self.config = config
        self.on_ui_event = on_ui_event

        self._token = secrets.token_hex(16)
        self._server_sock: socket.socket | None = None
        self._port: int = 0
        self._running = False
        self._accept_thread: threading.Thread | None = None

        self._client_lock = threading.Lock()
        self._client_sock: socket.socket | None = None
        self._connected_event = threading.Event()
        self._proc: subprocess.Popen | None = None
        self._last_snapshot: dict[str, Any] = {}

    @property
    def port(self) -> int:
        return self._port

    @property
    def is_connected(self) -> bool:
        return self._connected_event.is_set()

    @property
    def runtime_state_file(self) -> Path:
        return self.config.runtime_dir / "overlay_session.json"

    def start_server(self) -> int:
        if self._running and self._port:
            return self._port
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("127.0.0.1", 0))
        sock.listen(2)
        sock.settimeout(0.5)
        self._server_sock = sock
        self._port = int(sock.getsockname()[1])
        self._running = True
        self._accept_thread = threading.Thread(
            target=self._accept_loop,
            name="skydive-ipc-accept",
            daemon=True,
        )
        self._accept_thread.start()
        logger.info("OverlayBridgeServer listening on 127.0.0.1:%d", self._port)
        return self._port

    def launch_overlay(self, wait_timeout: float = 5.0) -> bool:
        """Ensure server is running and spawn the PySide6 overlay process if not connected."""
        if not self._running:
            self.start_server()
        if self.is_connected and self._proc is not None and self._proc.poll() is None:
            return True

        self._connected_event.clear()
        env = os.environ.copy()
        src_path = str(self.config.plugin_root / "src")
        existing_pp = env.get("PYTHONPATH", "")
        env["PYTHONPATH"] = f"{src_path}{os.pathsep}{existing_pp}" if existing_pp else src_path
        env["PYTHONUTF8"] = "1"
        env["SKYDIVE_EXCLUDE_CAPTURE"] = "1" if self.config.exclude_overlay_from_capture else "0"

        log_path = self.config.logs_dir / "overlay.log"
        log_file = open(log_path, "a", encoding="utf-8")

        cmd = [
            sys.executable,
            "-m",
            "workbuddy_skydive.overlay_app",
            "--port",
            str(self._port),
            "--token",
            self._token,
        ]
        creationflags = 0
        if os.name == "nt":
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)

        try:
            self._proc = subprocess.Popen(
                cmd,
                cwd=str(self.config.plugin_root),
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=log_file,
                stderr=log_file,
                creationflags=creationflags,
            )
            self._write_runtime_metadata()
        except Exception as exc:
            logger.exception("Failed to spawn overlay_app: %s", exc)
            return False

        connected = self._connected_event.wait(timeout=wait_timeout)
        if connected and self._last_snapshot:
            self.send(self._last_snapshot)
        return connected

    def _write_runtime_metadata(self) -> None:
        try:
            data = {
                "port": self._port,
                "token": self._token,
                "overlay_pid": self._proc.pid if self._proc else None,
                "controller_pid": os.getpid(),
                "started_at": time.time(),
            }
            self.runtime_state_file.write_text(json.dumps(data, indent=2), encoding="utf-8")
        except Exception:
            pass

    def send(self, payload: dict[str, Any]) -> bool:
        if payload.get("type") == "state_update":
            self._last_snapshot = payload
        raw = (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")
        with self._client_lock:
            sock = self._client_sock
            if sock is None:
                return False
            try:
                sock.sendall(raw)
                return True
            except Exception as exc:
                logger.debug("IPC send failed: %s", exc)
                self._drop_client_locked()
                return False

    def stop(self) -> None:
        self.send({"type": "shutdown"})
        self._running = False
        with self._client_lock:
            self._drop_client_locked()
        if self._server_sock is not None:
            try:
                self._server_sock.close()
            except Exception:
                pass
            self._server_sock = None
        if self._proc is not None:
            try:
                self._proc.wait(timeout=1.5)
            except Exception:
                try:
                    self._proc.terminate()
                except Exception:
                    pass
            self._proc = None
        try:
            if self.runtime_state_file.exists():
                self.runtime_state_file.unlink()
        except Exception:
            pass

    def _drop_client_locked(self) -> None:
        if self._client_sock is not None:
            try:
                self._client_sock.close()
            except Exception:
                pass
            self._client_sock = None
        self._connected_event.clear()

    def _accept_loop(self) -> None:
        while self._running and self._server_sock is not None:
            try:
                conn, _addr = self._server_sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break

            t = threading.Thread(
                target=self._handle_client,
                args=(conn,),
                name="skydive-ipc-client",
                daemon=True,
            )
            t.start()

    def _handle_client(self, conn: socket.socket) -> None:
        authed = False
        buf = b""
        conn.settimeout(1.0)
        try:
            while self._running:
                try:
                    chunk = conn.recv(65536)
                except socket.timeout:
                    continue
                if not chunk:
                    break
                buf += chunk
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    if not line.strip():
                        continue
                    try:
                        msg = json.loads(line.decode("utf-8"))
                    except Exception:
                        continue

                    if not authed:
                        if msg.get("type") == "hello" and msg.get("token") == self._token:
                            authed = True
                            with self._client_lock:
                                if self._client_sock is not None and self._client_sock is not conn:
                                    try:
                                        self._client_sock.close()
                                    except Exception:
                                        pass
                                self._client_sock = conn
                                self._connected_event.set()
                            logger.info("Overlay client authenticated")
                        else:
                            return
                    else:
                        if msg.get("type") == "ui_event" and self.on_ui_event is not None:
                            try:
                                self.on_ui_event(msg)
                            except Exception:
                                logger.exception("on_ui_event error")
        except Exception as exc:
            logger.debug("IPC client loop ended: %s", exc)
        finally:
            with self._client_lock:
                if self._client_sock is conn:
                    self._drop_client_locked()
            try:
                conn.close()
            except Exception:
                pass
