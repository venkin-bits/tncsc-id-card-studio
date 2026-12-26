"""Persistent batch queue manager with atomic writes and resume-on-restart."""
from __future__ import annotations

import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Any

from pathlib import Path

from core.card_spec import BRANCHES, COLORS, resolve_color
from core.paths import AppPaths, atomic_write_json, load_json_safe
from schema import coerce_record, empty_record, normalize_record, validate_record

STATUSES = ("QUEUED", "EXTRACTING", "READY_FOR_REVIEW", "REVIEWED", "EXPORTED")
DEFAULT_PHOTO = [0.004, 0.013, 0.16, 0.15]
DEFAULT_SIGNATURE = [0.53, 0.86, 0.31, 0.07]


@dataclass
class QueueItem:
    id: str
    filename: str
    imported_at: str
    status: str = "QUEUED"
    branch: str = "north"
    card_color: str = "blue"
    record: dict[str, str] = field(default_factory=empty_record)
    photo_crop: list[float] = field(default_factory=lambda: list(DEFAULT_PHOTO))
    signature_crop: list[float] = field(default_factory=lambda: list(DEFAULT_SIGNATURE))
    extraction: dict[str, Any] = field(default_factory=dict)
    rotation: int = 0
    error: str = ""
    exported_files: list[str] = field(default_factory=list)
    updated_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["issues"] = validate_record(self.record)
        photo = Path(str(self.record.get("photo_path") or ""))
        sig = Path(str(self.record.get("signature_path") or ""))
        payload["has_photo"] = photo.is_file()
        payload["has_signature"] = sig.is_file()
        payload["updated_at"] = self.updated_at or self.imported_at
        return payload


class QueueManager:
    """Thread-safe ordered batch worklist stored in DATA_DIR/queue_state.json."""

    def __init__(self, paths: AppPaths) -> None:
        self.paths = paths
        self._lock = threading.RLock()
        self._items: list[QueueItem] = []
        self._active_id: str | None = None
        self._rev = 0  # lets the UI ignore replies that arrive out of order
        self._settings: dict[str, Any] = {
            "output_dir": "",
            "last_branch": "north",
            "hybrid_enabled": False,
            "check_updates": True,
        }
        self._load()

    def _load(self) -> None:
        saved_settings = load_json_safe(self.paths.settings_file, {})
        if isinstance(saved_settings, dict):
            self._settings.update(saved_settings)

        saved_queue = load_json_safe(self.paths.queue_state_file, {})
        if not isinstance(saved_queue, dict):
            return
        loaded: list[QueueItem] = []
        for raw in saved_queue.get("items", []):
            try:
                status = raw.get("status", "QUEUED")
                # Recover items interrupted mid-OCR on crash/exit
                if status == "EXTRACTING":
                    status = "QUEUED"
                if status not in STATUSES:
                    status = "QUEUED"
                branch = raw.get("branch", "north")
                if branch not in BRANCHES:
                    branch = "north"
                record = coerce_record(raw.get("record") or empty_record())
                item = QueueItem(
                    id=str(raw["id"]),
                    filename=str(raw.get("filename", "scan.png")),
                    imported_at=str(raw.get("imported_at", "")),
                    status=status,
                    branch=branch,
                    card_color=raw.get("card_color", "blue") if raw.get("card_color") in COLORS else "blue",
                    record=record,
                    photo_crop=list(raw.get("photo_crop") or DEFAULT_PHOTO),
                    signature_crop=list(raw.get("signature_crop") or DEFAULT_SIGNATURE),
                    extraction=dict(raw.get("extraction") or {}),
                    rotation=int(raw.get("rotation", 0)) % 360,
                    error=str(raw.get("error", "")),
                    exported_files=list(raw.get("exported_files") or []),
                    updated_at=str(raw.get("updated_at") or raw.get("imported_at") or ""),
                )
                loaded.append(item)
            except (KeyError, ValueError, TypeError):
                continue
        self._items = loaded
        active = saved_queue.get("active_id")
        if active and any(item.id == active for item in self._items):
            self._active_id = active
        elif self._items:
            self._active_id = self._items[0].id

    def _touch(self, item: QueueItem) -> None:
        # Sub-second: the UI uses this to know when a photo/signature image changed.
        item.updated_at = datetime.now().isoformat()

    def _persist_locked(self) -> None:
        self._rev += 1
        atomic_write_json(
            self.paths.queue_state_file,
            {
                "version": "2.0.0",
                "active_id": self._active_id,
                "items": [asdict(item) for item in self._items],
            },
        )

    def save_settings(self, updates: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            for key in ("output_dir", "last_branch", "hybrid_enabled", "check_updates"):
                if key in updates:
                    self._settings[key] = updates[key]
            if self._settings.get("last_branch") not in BRANCHES:
                self._settings["last_branch"] = "north"
            atomic_write_json(self.paths.settings_file, self._settings)
            return dict(self._settings)

    def get_settings(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._settings)

    def add_item(
        self,
        filename: str,
        branch: str | None = None,
        photo_crop: list[float] | None = None,
        signature_crop: list[float] | None = None,
        record: dict[str, str] | None = None,
        item_id: str | None = None,
    ) -> QueueItem:
        with self._lock:
            resolved_branch = branch if branch in BRANCHES else self._settings.get("last_branch", "north")
            item = QueueItem(
                id=item_id or f"rec-{uuid.uuid4().hex[:10]}",
                filename=filename,
                imported_at=time.strftime("%Y-%m-%d %H:%M:%S"),
                status="QUEUED",
                branch=resolved_branch,
                card_color="blue",
                record=record or empty_record(),
                photo_crop=list(photo_crop or DEFAULT_PHOTO),
                signature_crop=list(signature_crop or DEFAULT_SIGNATURE),
            )
            self._touch(item)
            self._items.append(item)
            if self._active_id is None:
                self._active_id = item.id
            self._persist_locked()
            return item

    def get_item(self, item_id: str) -> QueueItem | None:
        with self._lock:
            for item in self._items:
                if item.id == item_id:
                    return item
            return None

    def set_active(self, item_id: str) -> QueueItem:
        with self._lock:
            item = self._require_locked(item_id)
            self._active_id = item.id
            self._persist_locked()
            return item

    def next_queued_id(self) -> str | None:
        with self._lock:
            for item in self._items:
                if item.status == "QUEUED":
                    return item.id
            return None

    def mark_extracting(self, item_id: str) -> None:
        with self._lock:
            item = self.get_item(item_id)
            if item and item.status == "QUEUED":
                item.status = "EXTRACTING"
                item.error = ""
                self._touch(item)
                self._persist_locked()

    def apply_extraction(
        self,
        item_id: str,
        record: dict[str, str],
        metadata: dict[str, Any],
        signature_crop: list[float] | None = None,
    ) -> None:
        with self._lock:
            item = self.get_item(item_id)
            if not item:
                return
            if item.status not in ("QUEUED", "EXTRACTING"):
                return  # reviewed by hand while OCR was still running
            normalized = normalize_record(record)
            # Whatever is already filled in was typed by the operator; OCR only fills gaps.
            normalized.update({key: value for key, value in item.record.items() if value})
            normalized["photo_path"] = item.record["photo_path"]
            normalized["signature_path"] = item.record["signature_path"]
            item.record = normalized
            item.card_color = resolve_color(normalized["designation"], item.card_color)
            detected = item.extraction.get("branch") or metadata.get("branch")
            if detected in BRANCHES:
                item.branch = detected
            if signature_crop:
                item.signature_crop = list(signature_crop)
            item.extraction = dict(metadata)
            item.status = "READY_FOR_REVIEW"
            item.error = ""
            self._touch(item)
            self._persist_locked()

    def mark_error(self, item_id: str, message: str) -> None:
        with self._lock:
            item = self.get_item(item_id)
            if not item:
                return
            item.status = "READY_FOR_REVIEW"
            item.error = message
            self._touch(item)
            self._persist_locked()

    def update_record(
        self,
        item_id: str,
        record_data: dict[str, Any],
        mark_reviewed: bool = False,
        branch: str | None = None,
        card_color: str | None = None,
        rotation: int | None = None,
    ) -> QueueItem:
        with self._lock:
            item = self._require_locked(item_id)
            incoming = normalize_record({**item.record, **record_data})
            incoming["photo_path"] = item.record["photo_path"]
            incoming["signature_path"] = item.record["signature_path"]
            item.record = incoming
            if branch in BRANCHES:
                item.branch = branch
                if item.status in ("QUEUED", "EXTRACTING"):
                    item.extraction["branch"] = branch  # chosen by hand; OCR must not change it
            requested_color = card_color if card_color in COLORS else item.card_color
            item.card_color = resolve_color(incoming["designation"], requested_color)
            if rotation is not None:
                item.rotation = int(rotation) % 360
            if mark_reviewed:
                issues = validate_record(item.record)
                if issues:
                    raise ValueError(f"Fix {len(issues)} validation issue(s) before marking reviewed")
                item.status = "REVIEWED"
            elif item.status in ("REVIEWED", "EXPORTED") and validate_record(item.record):
                item.status = "READY_FOR_REVIEW"  # an edit broke it; keep it out of the batch ZIP
            self._touch(item)
            self._persist_locked()
            return item

    def set_media_paths(
        self,
        item_id: str,
        photo_path: str | None = None,
        signature_path: str | None = None,
    ) -> QueueItem:
        with self._lock:
            item = self._require_locked(item_id)
            if photo_path is not None:
                item.record["photo_path"] = str(photo_path)
            if signature_path is not None:
                item.record["signature_path"] = str(signature_path)
            self._touch(item)
            self._persist_locked()
            return item

    def update_crops(
        self, item_id: str, photo_crop: list[float] | None, signature_crop: list[float] | None
    ) -> QueueItem:
        with self._lock:
            item = self._require_locked(item_id)
            if photo_crop:
                item.photo_crop = [float(v) for v in photo_crop]
            if signature_crop:
                item.signature_crop = [float(v) for v in signature_crop]
            self._touch(item)
            self._persist_locked()
            return item

    def mark_exported(self, item_id: str, files: list[str]) -> QueueItem:
        with self._lock:
            item = self._require_locked(item_id)
            item.status = "EXPORTED"
            item.exported_files = list(files)
            self._touch(item)
            self._persist_locked()
            return item

    def remove_item(self, item_id: str) -> None:
        with self._lock:
            self._items = [item for item in self._items if item.id != item_id]
            if self._active_id == item_id:
                self._active_id = self._items[0].id if self._items else None
            self._persist_locked()

    def clear_all(self) -> int:
        with self._lock:
            removed = len(self._items)
            self._items = []
            self._active_id = None
            self._persist_locked()
            return removed

    def exportable_items(self) -> list[QueueItem]:
        with self._lock:
            return [item for item in self._items if item.status in ("REVIEWED", "EXPORTED")]

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            counts = {s: 0 for s in STATUSES}
            for item in self._items:
                counts[item.status] = counts.get(item.status, 0) + 1
            return {
                "rev": self._rev,
                "active_id": self._active_id,
                "counts": counts,
                "total": len(self._items),
                "items": [item.to_dict() for item in self._items],
                "settings": dict(self._settings),
            }

    def _require_locked(self, item_id: str) -> QueueItem:
        for item in self._items:
            if item.id == item_id:
                return item
        raise ValueError(f"Queue item not found: {item_id}")
