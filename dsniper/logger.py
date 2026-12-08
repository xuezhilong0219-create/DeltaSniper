"""运行日志留档：控制台/GUI 之外再写一份到文件，出问题可回溯。

位置：%USERPROFILE%\.delta_sniper\logs\dsniper-YYYYMMDD.log
单个文件超过 2MB 自动换名，目录里最多保留 10 个文件。
"""
from __future__ import annotations

import os
import threading
import time

LOG_DIR = os.path.join(os.path.expanduser("~"), ".delta_sniper", "logs")
MAX_BYTES = 2 * 1024 * 1024
MAX_FILES = 10


class FileLogger:
    def __init__(self, directory: str = LOG_DIR):
        self.dir = directory
        self._lock = threading.Lock()
        self._path = ""
        try:
            os.makedirs(self.dir, exist_ok=True)
        except Exception:
            self.dir = ""

    @property
    def path(self) -> str:
        return self._path or os.path.join(self.dir or "", "")

    def _ensure(self) -> str:
        day = time.strftime("%Y%m%d")
        path = os.path.join(self.dir, f"dsniper-{day}.log")
        if path != self._path:
            self._path = path
        return path

    def write(self, level: str, message: str) -> None:
        if not self.dir:
            return
        line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} [{level.upper():<5}] {message}\n"
        with self._lock:
            try:
                path = self._ensure()
                try:
                    if os.path.getsize(path) > MAX_BYTES:
                        os.replace(path, path[:-4] + f"-{int(time.time())}.log")
                        self._prune()
                except OSError:
                    pass
                with open(path, "a", encoding="utf-8") as f:
                    f.write(line)
            except Exception:
                pass

    def _prune(self) -> None:
        try:
            files = sorted(
                (os.path.join(self.dir, n) for n in os.listdir(self.dir)
                 if n.startswith("dsniper-") and n.endswith(".log")),
                key=lambda p: os.path.getmtime(p))
            for old in files[:-MAX_FILES]:
                os.remove(old)
        except Exception:
            pass


_INSTANCE: FileLogger | None = None


def get_logger() -> FileLogger:
    global _INSTANCE
    if _INSTANCE is None:
        _INSTANCE = FileLogger()
    return _INSTANCE
