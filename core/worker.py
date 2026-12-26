"""Daemon background OCR worker using ThreadPoolExecutor(max_workers=1).

Keeps ONNX inference thread-safe while the operator reviews already-extracted
cards with zero wait time.
"""
from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Callable

from PIL import Image

from core.cropper import save_signature
from core.extractor import extract_local
from core.paths import AppPaths
from core.queue_manager import QueueManager


class BackgroundOCRWorker:
    """Single-threaded daemon queue processor for local ONNX OCR."""

    def __init__(
        self,
        queue: QueueManager,
        paths: AppPaths,
        on_event: Callable[[str], None] | None = None,
    ) -> None:
        self.queue = queue
        self.paths = paths
        self.on_event = on_event
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="tncsc-ocr")
        self._thread = threading.Thread(target=self._loop, name="tncsc-ocr-dispatch", daemon=True)

    def start(self) -> None:
        if not self._thread.is_alive():
            self._thread.start()
            self._wake.set()

    def notify(self) -> None:
        """Wake the worker immediately after batch import."""
        self._wake.set()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        self._executor.shutdown(wait=False, cancel_futures=True)

    def _loop(self) -> None:
        while not self._stop.is_set():
            next_id = self.queue.next_queued_id()
            if not next_id:
                self._wake.wait(timeout=1.5)
                self._wake.clear()
                continue
            future = self._executor.submit(self._process_one, next_id)
            try:
                future.result()
            except Exception as exc:
                self.queue.mark_error(next_id, f"OCR failed: {exc}")

    def _process_one(self, item_id: str) -> None:
        item = self.queue.get_item(item_id)
        if not item or self._stop.is_set():
            return
        scan_path = self.paths.item_dir(item_id) / "scan.png"
        if not scan_path.is_file():
            self.queue.mark_error(item_id, "Source scan missing")
            return

        self.queue.mark_extracting(item_id)
        with Image.open(scan_path) as source:
            scan = source.convert("RGB").copy()

        sig_out = self.paths.item_dir(item_id) / "signature.png"
        sig_before = sig_out.stat().st_mtime_ns if sig_out.is_file() else None
        record, metadata = extract_local(scan)
        if self._stop.is_set() or self.queue.get_item(item_id) is None:
            return
        refined_sig = None
        regions = metadata.get("regions") or {}
        sig_now = sig_out.stat().st_mtime_ns if sig_out.is_file() else None
        # Skip if the operator replaced or re-cropped the signature while OCR ran.
        if regions.get("signature_path") and sig_now == sig_before:
            cand_sig = list(regions["signature_path"])
            try:
                save_signature(scan, tuple(cand_sig), sig_out)
                refined_sig = cand_sig
                self.queue.set_media_paths(item_id, signature_path=str(sig_out.resolve()))
            except ValueError:
                refined_sig = None

        self.queue.apply_extraction(item_id, record, metadata, signature_crop=refined_sig)
        if self.on_event:
            self.on_event(item_id)
