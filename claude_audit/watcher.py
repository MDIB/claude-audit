"""
File watcher for audit log files.
Uses watchdog for inotify-based notifications; falls back gracefully.
"""
from __future__ import annotations

import threading
from pathlib import Path
from typing import Callable

from watchdog.events import FileModifiedEvent, FileSystemEventHandler
from watchdog.observers import Observer


class _Handler(FileSystemEventHandler):
    def __init__(self, log_path: str, callback: Callable[[str], None]) -> None:
        super().__init__()
        self._log_path = str(Path(log_path).resolve())
        self._callback = callback
        self._offset = 0
        self._lock = threading.Lock()
        # Seed offset to end of file so we only tail new data
        try:
            self._offset = Path(log_path).stat().st_size
        except OSError:
            self._offset = 0

    def on_modified(self, event: FileModifiedEvent) -> None:
        if str(Path(event.src_path).resolve()) != self._log_path:
            return
        with self._lock:
            try:
                with open(self._log_path, "r", encoding="utf-8", errors="replace") as f:
                    f.seek(self._offset)
                    new_text = f.read()
                    self._offset = f.tell()
                if new_text:
                    self._callback(new_text)
            except OSError:
                pass


class ProjectWatcher:
    """
    Watches a single audit log file for new content.
    Thread-safe. Call start() on mount, stop() on unmount.

    callback(new_text: str) is called from a background thread whenever
    new bytes are appended to the file. Schedule to main thread via
    Textual's app.call_from_thread().
    """

    def __init__(self, log_path: str, callback: Callable[[str], None]) -> None:
        self._log_path = log_path
        self._handler = _Handler(log_path, callback)
        self._observer = Observer()
        watch_dir = str(Path(log_path).parent)
        self._observer.schedule(self._handler, watch_dir, recursive=False)

    def start(self) -> None:
        self._observer.start()

    def stop(self) -> None:
        self._observer.stop()
        self._observer.join(timeout=2)
