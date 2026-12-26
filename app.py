"""TNCSC ID Card Studio v2.0 — Native pywebview loopback server & entrypoint."""
from __future__ import annotations

import argparse
import io
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
import traceback
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote, unquote, urlparse

_APP_ROOT = Path(__file__).resolve().parent
if str(_APP_ROOT) not in sys.path:
    sys.path.insert(0, str(_APP_ROOT))
try:
    os.chdir(_APP_ROOT)
except OSError:
    pass

from PIL import Image

from core.biodata_form import build_biodata_pdf
from core.card_generator import build_svg, jpeg_bytes, render_back, render_front, render_sheet
from core.card_spec import BRANCHES, COLORS, get_card_spec_payload, resolve_color
from core.cropper import (
    detect_photo_crop,
    detect_signature_crop,
    load_scan_pages,
    normalize_scan,
    save_photo,
    save_signature,
    save_uploaded_media,
)
from core.lifecycle import DesktopBridge, launch_native_window, pick_free_port
from core.paths import APP_DIR, ASSETS_DIR, CARD_ASSETS_DIR, UI_DIR, AppPaths
from core.queue_manager import QueueManager
from core.version import APP_NAME, APP_VERSION
from core.worker import BackgroundOCRWorker
from schema import empty_record, normalize_record, validate_record
import updater

SESSION_TOKEN = secrets.token_urlsafe(32)


def _export_stem(name: str, ecpf: str = "") -> str:
    def _clean(val: str) -> str:
        c = re.sub(r"[^A-Za-z0-9._-]+", "_", str(val or "").strip())
        c = re.sub(r"\.{2,}", ".", c)
        return re.sub(r"_+", "_", c).strip("._-")
    n = _clean(name)
    e = _clean(ecpf)
    if n and e:
        return f"{n}_{e}"
    return n or e or "TNCSC_ID_Card"


def _default_export_dir(paths: AppPaths) -> Path:
    """Prefer the user's Downloads folder when available & writable, else DATA_DIR/exports."""
    downloads = Path.home() / "Downloads"
    if downloads.is_dir():
        try:
            probe = downloads / ".tncsc_write_test"
            probe.write_bytes(b"")
            probe.unlink(missing_ok=True)
            return downloads
        except OSError:
            pass
    return paths.exports_dir


def _resolve_export_dir(paths: AppPaths, settings: dict) -> Path:
    custom = str(settings.get("output_dir") or "").strip()
    if custom:
        try:
            candidate = Path(custom).expanduser()
            candidate.mkdir(parents=True, exist_ok=True)
            probe = candidate / ".tncsc_write_test"
            probe.write_bytes(b"")
            probe.unlink(missing_ok=True)
            return candidate
        except OSError:
            pass
    return _default_export_dir(paths)


def _write_export_file(paths: AppPaths, save_dir: Path, fname: str, payload: bytes) -> Path:
    target = (save_dir / fname).resolve()
    target.write_bytes(payload)
    backup = (paths.exports_dir / fname).resolve()
    if backup != target:
        try:
            backup.write_bytes(payload)
        except OSError:
            pass
    return target


def _open_local_path(target_str: str, reveal: bool = False) -> None:
    target = Path(target_str).expanduser().resolve()
    if not target.exists():
        raise ValueError("File or folder no longer exists")
    if os.name == "nt":
        if reveal and target.is_file():
            subprocess.Popen(["explorer", "/select,", str(target)])
        else:
            os.startfile(str(target))  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        cmd = ["open", "-R", str(target)] if (reveal and target.is_file()) else ["open", str(target)]
        subprocess.Popen(cmd)
    else:
        open_target = target.parent if (reveal and target.is_file()) else target
        subprocess.Popen(["xdg-open", str(open_target)])


def make_handler(paths: AppPaths, queue: QueueManager, worker: BackgroundOCRWorker, bridge: DesktopBridge):
    class StudioHandler(BaseHTTPRequestHandler):
        server_version = f"TNCSCStudio/{APP_VERSION}"

        def log_message(self, format: str, *args) -> None:
            pass

        def _send(self, status: int, body: bytes, content_type: str,
                  download: str | None = None, saved_to: str | None = None,
                  saved_file: str | None = None) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            if download:
                self.send_header("Content-Disposition", f'attachment; filename="{download}"')
                self.send_header("X-Filename", quote(download, safe=""))
            if saved_to:
                self.send_header("X-Saved-To", quote(saved_to, safe=""))
            if saved_file:
                self.send_header("X-Saved-File", quote(saved_file, safe=""))
            self.end_headers()
            self.wfile.write(body)

        def _json(self, status: int, payload: dict) -> None:
            self._send(status, json.dumps(payload, ensure_ascii=False).encode("utf-8"), "application/json")

        def _allowed(self, mutation: bool = False) -> bool:
            port = self.server.server_port
            host = self.headers.get("Host", "")
            if host not in {f"127.0.0.1:{port}", f"localhost:{port}"}:
                return False
            if mutation:
                origin = self.headers.get("Origin", "")
                if origin and origin not in {f"http://127.0.0.1:{port}", f"http://localhost:{port}"}:
                    return False
                token = self.headers.get("X-Session-Token", "")
                return secrets.compare_digest(token, SESSION_TOKEN)
            return True

        def _read_body(self) -> bytes:
            length = int(self.headers.get("Content-Length", "0"))
            if length < 0 or length > 60 * 1024 * 1024:
                raise ValueError("Payload size out of allowed bounds")
            return self.rfile.read(length)

        def _do_get(self) -> None:
            if not self._allowed(mutation=False):
                self._json(403, {"error": "Forbidden"})
                return
            path = urlparse(self.path).path

            if path == "/":
                html = (UI_DIR / "index.html").read_text("utf-8")
                html = html.replace("__SESSION_TOKEN__", SESSION_TOKEN).replace("__APP_VERSION__", APP_VERSION)
                self._send(200, html.encode("utf-8"), "text/html; charset=utf-8")
            elif path == "/health":
                self._json(200, {"status": "ok", "app": APP_NAME, "version": APP_VERSION})
            elif path == "/api/card-spec":
                self._json(200, get_card_spec_payload())
            elif path == "/api/queue":
                snap = queue.snapshot()
                snap["effective_export_dir"] = str(_resolve_export_dir(paths, queue.get_settings()))
                self._json(200, snap)
            elif path == "/api/version":
                self._json(200, {"app": APP_NAME, "version": APP_VERSION})
            elif path == "/api/update/check":
                self._json(200, updater.check_for_updates())
            elif path == "/api/biodata-form":
                pdf_data = build_biodata_pdf()
                self._send(200, pdf_data, "application/pdf", download="TNCSC_Employee_Bio_Data_Form.pdf")
            elif path in {"/ui/style.css", "/ui/app.js"}:
                name = Path(path).name
                target = (UI_DIR / name).resolve()
                if target.parent != UI_DIR.resolve() or not target.is_file():
                    self._json(404, {"error": "Not found"})
                    return
                mime = "text/css; charset=utf-8" if name.endswith(".css") else "text/javascript; charset=utf-8"
                self._send(200, target.read_bytes(), mime)
            elif path in {"/assets/logo.png", "/assets/tncsc_logo.png"}:
                logo = ASSETS_DIR / "logo.png"
                if not logo.is_file():
                    logo = ASSETS_DIR / "tncsc_logo.png"
                if not logo.is_file():
                    self._json(404, {"error": "Logo not found"})
                    return
                self._send(200, logo.read_bytes(), "image/png")
            elif path.startswith("/assets/card/"):
                name = Path(path).name
                target = (CARD_ASSETS_DIR / name).resolve()
                if path != f"/assets/card/{name}" or target.parent != CARD_ASSETS_DIR.resolve() or not target.is_file():
                    self._json(404, {"error": "Asset not found"})
                    return
                mime = "image/jpeg" if target.suffix.lower() in {".jpg", ".jpeg"} else "image/png"
                self._send(200, target.read_bytes(), mime)
            elif path.startswith("/api/media/"):
                parts = [p for p in path.split("/") if p]
                if len(parts) != 4:
                    self._json(404, {"error": "Invalid media path"})
                    return
                item_id, kind = parts[2], parts[3]
                if kind not in {"scan", "photo", "signature"}:
                    self._json(404, {"error": "Unknown media kind"})
                    return
                target = paths.item_dir(item_id) / f"{kind}.png"
                if not target.is_file():
                    self._json(404, {"error": "Image unavailable"})
                    return
                self._send(200, target.read_bytes(), "image/png")
            else:
                self._json(404, {"error": "Not found"})

        def do_GET(self) -> None:
            try:
                self._do_get()
            except Exception as exc:
                self._json(500, {"error": f"Server error: {exc}"})

        def do_POST(self) -> None:
            if not self._allowed(mutation=True):
                self._json(403, {"error": "Forbidden"})
                return
            try:
                body = self._read_body()
                path = urlparse(self.path).path

                if path == "/api/import-batch":
                    filename = unquote(self.headers.get("X-Filename", "scan.jpg"))
                    branch = self.headers.get("X-Branch", queue.get_settings().get("last_branch", "north"))
                    pages = load_scan_pages(body, filename)
                    created_ids: list[str] = []
                    for page_idx, raw_page in enumerate(pages, start=1):
                        image = normalize_scan(raw_page)
                        display_name = f"{filename} (p{page_idx})" if len(pages) > 1 else filename
                        photo_box = list(detect_photo_crop(image))
                        sig_box = list(detect_signature_crop(image))
                        item = queue.add_item(
                            filename=display_name,
                            branch=branch if branch in BRANCHES else "north",
                            photo_crop=photo_box,
                            signature_crop=sig_box,
                        )
                        item_dir = paths.item_dir(item.id)
                        image.save(item_dir / "scan.png", format="PNG")
                        save_photo(image, tuple(photo_box), item_dir / "photo.png")
                        photo_file = str((item_dir / "photo.png").resolve())
                        try:
                            save_signature(image, tuple(sig_box), item_dir / "signature.png")
                            sig_file = str((item_dir / "signature.png").resolve())
                        except ValueError:
                            sig_file = ""
                        queue.set_media_paths(item.id, photo_path=photo_file, signature_path=sig_file)
                        created_ids.append(item.id)
                    worker.notify()
                    self._json(200, {"imported_ids": created_ids, "queue": queue.snapshot()})

                elif path == "/api/queue/select":
                    data = json.loads(body)
                    queue.set_active(str(data["id"]))
                    self._json(200, queue.snapshot())

                elif path == "/api/queue/delete":
                    data = json.loads(body)
                    queue.remove_item(str(data["id"]))
                    self._json(200, queue.snapshot())

                elif path == "/api/cache/clear":
                    cleared_items = queue.clear_all()
                    cleared_files = 0
                    for folder in (paths.queue_dir, paths.exports_dir):
                        if not folder.is_dir():
                            continue
                        for entry in list(folder.iterdir()):
                            try:
                                if entry.is_dir():
                                    shutil.rmtree(entry)
                                else:
                                    entry.unlink(missing_ok=True)
                                cleared_files += 1
                            except OSError:
                                pass
                    snap = queue.snapshot()
                    snap["effective_export_dir"] = str(_resolve_export_dir(paths, queue.get_settings()))
                    self._json(200, {
                        "cleared_items": cleared_items,
                        "cleared_files": cleared_files,
                        "queue": snap,
                    })

                elif path == "/api/queue/save":
                    data = json.loads(body)
                    item = queue.update_record(
                        item_id=str(data["id"]),
                        record_data=data["record"],
                        mark_reviewed=bool(data.get("mark_reviewed", False)),
                        branch=data.get("branch"),
                        card_color=data.get("card_color"),
                        rotation=data.get("rotation"),
                    )
                    self._json(200, {"item": item.to_dict(), "queue": queue.snapshot()})

                elif path == "/api/crops":
                    data = json.loads(body)
                    item_id = str(data["id"])
                    item_dir = paths.item_dir(item_id)
                    scan_path = item_dir / "scan.png"
                    if not scan_path.is_file():
                        raise ValueError("Source scan missing")
                    with Image.open(scan_path) as source:
                        scan = source.convert("RGB").copy()
                    # Only re-cut the box that moved, so a replaced photo/signature is kept.
                    photo_crop = [float(v) for v in data["photo_crop"]] if data.get("photo_crop") else None
                    sig_crop = [float(v) for v in data["signature_crop"]] if data.get("signature_crop") else None
                    if photo_crop:
                        save_photo(scan, tuple(photo_crop), item_dir / "photo.png")
                        queue.set_media_paths(item_id, photo_path=str((item_dir / "photo.png").resolve()))
                    if sig_crop:
                        try:
                            save_signature(scan, tuple(sig_crop), item_dir / "signature.png")
                            queue.set_media_paths(item_id, signature_path=str((item_dir / "signature.png").resolve()))
                        except ValueError:
                            pass
                    item = queue.update_crops(item_id, photo_crop, sig_crop)
                    self._json(200, {"item": item.to_dict(), "queue": queue.snapshot()})

                elif path == "/api/media/replace":
                    item_id = self.headers.get("X-Item-Id", "")
                    kind = self.headers.get("X-Kind", "").lower()
                    if kind not in {"photo", "signature"}:
                        raise ValueError("X-Kind must be photo or signature")
                    item_dir = paths.item_dir(item_id)
                    dst = item_dir / f"{kind}.png"
                    save_uploaded_media(body, kind, dst)
                    if queue.get_item(item_id):
                        if kind == "photo":
                            queue.set_media_paths(item_id, photo_path=str(dst.resolve()))
                        else:
                            queue.set_media_paths(item_id, signature_path=str(dst.resolve()))
                    self._json(200, queue.snapshot())

                elif path == "/api/settings":
                    data = json.loads(body)
                    updated = queue.save_settings(data)
                    self._json(200, {"settings": updated, "effective_export_dir": str(_resolve_export_dir(paths, updated))})

                elif path == "/api/choose-folder":
                    current = str(_resolve_export_dir(paths, queue.get_settings()))
                    selected = bridge.choose_folder(current)
                    if selected:
                        queue.save_settings({"output_dir": selected})
                    settings = queue.get_settings()
                    self._json(200, {
                        "path": selected,
                        "settings": settings,
                        "effective_export_dir": str(_resolve_export_dir(paths, settings)),
                    })

                elif path == "/api/biodata-form":
                    pdf_data = build_biodata_pdf()
                    fname = "TNCSC_Employee_Bio_Data_Form.pdf"
                    save_dir = _resolve_export_dir(paths, queue.get_settings())
                    saved_file = _write_export_file(paths, save_dir, fname, pdf_data)
                    self._send(200, pdf_data, "application/pdf", download=fname, saved_to=str(save_dir), saved_file=str(saved_file))

                elif path == "/api/open-path":
                    data = json.loads(body) if body else {}
                    target = str(data.get("path") or "").strip() or str(_resolve_export_dir(paths, queue.get_settings()))
                    _open_local_path(target, reveal=bool(data.get("reveal", False)))
                    self._json(200, {"ok": True, "path": target})

                elif path == "/api/save-as":
                    data = json.loads(body)
                    src = Path(str(data["source_path"])).expanduser().resolve()
                    if not src.is_file():
                        raise ValueError("Downloaded file not found on disk")
                    ext = src.suffix.lower()
                    if ext == ".svg":
                        ft = ("SVG Vector (*.svg)", "All Files (*.*)")
                    elif ext in {".jpg", ".jpeg"}:
                        ft = ("JPEG Image (*.jpg;*.jpeg)", "All Files (*.*)")
                    elif ext == ".zip":
                        ft = ("ZIP Archive (*.zip)", "All Files (*.*)")
                    else:
                        ft = ("All Files (*.*)",)
                    dest = bridge.save_file_copy(src.name, str(src.parent), file_types=ft)
                    if dest:
                        dest_path = Path(dest).expanduser()
                        dest_path.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(src, dest_path)
                    self._json(200, {"saved": bool(dest), "path": dest})

                elif path == "/api/preview":
                    data = json.loads(body)
                    rec, item_dir = empty_record(), paths.queue_dir
                    if data.get("id"):
                        item = queue.get_item(str(data["id"]))
                        if not item:
                            raise ValueError("Item not found")
                        rec = normalize_record({**item.record, **data["record"]})
                        item_dir = paths.item_dir(item.id)
                    color = resolve_color(rec["designation"], data.get("card_color", "blue"))
                    branch = data.get("branch", "north")
                    self._json(200, {
                        "front": build_svg("front", rec, item_dir, color, branch=branch, custom_assets_dir=paths.custom_assets_dir).decode("utf-8"),
                        "back": build_svg("back", rec, item_dir, color).decode("utf-8"),
                        "card_color": color,
                    })

                elif path == "/api/export":
                    data = json.loads(body)
                    item_id = str(data["id"])
                    kind = str(data.get("kind", "sheet_svg")).lower()
                    if kind not in {"front_svg", "back_svg", "sheet_svg", "front_jpg", "back_jpg", "sheet_jpg"}:
                        raise ValueError("Only SVG and JPEG downloads are supported")
                    dpi = 600 if int(data.get("dpi", 600) or 600) == 600 else 300
                    item = queue.get_item(item_id)
                    if not item:
                        raise ValueError("Item not found")
                    issues = validate_record(item.record)
                    if issues:
                        self._json(422, {"error": "Fix highlighted fields before downloading", "issues": issues})
                        return
                    photo_ok = Path(item.record.get("photo_path") or "").is_file()
                    sig_ok = Path(item.record.get("signature_path") or "").is_file()
                    if (not photo_ok or not sig_ok) and not data.get("confirm_missing_media"):
                        missing = [n for n, ok in (("photo", photo_ok), ("signature", sig_ok)) if not ok]
                        self._json(409, {
                            "error": f"Missing { ' and '.join(missing) } — confirm to download anyway",
                            "missing": missing,
                            "requires_confirmation": True,
                        })
                        return
                    item_dir = paths.item_dir(item_id)
                    color = resolve_color(item.record["designation"], item.card_color)
                    stem = _export_stem(item.record["name"], item.record["ecpf_no"])
                    if kind in {"front_svg", "back_svg", "sheet_svg"}:
                        side = kind.split("_", 1)[0]
                        payload = build_svg(side, item.record, item_dir, color, branch=item.branch, custom_assets_dir=paths.custom_assets_dir)
                        mime, fname = "image/svg+xml", f"{stem}-{side}.svg"
                    else:
                        front = render_front(item.record, item_dir, color, branch=item.branch, custom_assets_dir=paths.custom_assets_dir, dpi=dpi)
                        back = render_back(item.record, item_dir, color, dpi=dpi)
                        if kind == "front_jpg":
                            payload, mime, fname = jpeg_bytes(front, dpi=dpi), "image/jpeg", f"{stem}-front.jpg"
                        elif kind == "back_jpg":
                            payload, mime, fname = jpeg_bytes(back, dpi=dpi), "image/jpeg", f"{stem}-back.jpg"
                        else:
                            sheet = render_sheet(front, back, item.record, item.branch, dpi=dpi)
                            payload, mime, fname = jpeg_bytes(sheet, dpi=dpi), "image/jpeg", f"{stem}-sheet.jpg"

                    save_dir = _resolve_export_dir(paths, queue.get_settings())
                    saved_file = _write_export_file(paths, save_dir, fname, payload)
                    queue.mark_exported(item_id, [str(saved_file)])
                    self._send(200, payload, mime, download=fname, saved_to=str(save_dir), saved_file=str(saved_file))

                elif path == "/api/export-all":
                    eligible = queue.exportable_items()
                    if not eligible:
                        raise ValueError("No reviewed items available to download")
                    req_data = json.loads(body) if body else {}
                    req_fmt = str(req_data.get("format", "svg")).lower()
                    if req_fmt not in {"svg", "jpg", "jpeg"}:
                        raise ValueError("Only SVG and JPEG batch downloads are supported")
                    fmt = "svg" if req_fmt == "svg" else "jpg"
                    dpi = 600 if int(req_data.get("dpi", 600) or 600) == 600 else 300
                    save_dir = _resolve_export_dir(paths, queue.get_settings())
                    buf = io.BytesIO()
                    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                        for item in eligible:
                            item_dir = paths.item_dir(item.id)
                            color = resolve_color(item.record["designation"], item.card_color)
                            stem = _export_stem(item.record["name"], item.record["ecpf_no"])
                            if fmt == "svg":
                                img_data = build_svg("sheet", item.record, item_dir, color, branch=item.branch, custom_assets_dir=paths.custom_assets_dir)
                            else:
                                front = render_front(item.record, item_dir, color, branch=item.branch, custom_assets_dir=paths.custom_assets_dir, dpi=dpi)
                                back = render_back(item.record, item_dir, color, dpi=dpi)
                                sheet = render_sheet(front, back, item.record, item.branch, dpi=dpi)
                                img_data = jpeg_bytes(sheet, dpi=dpi)
                            fname = f"{stem}-sheet.{fmt}"
                            saved_item = _write_export_file(paths, save_dir, fname, img_data)
                            zf.writestr(fname, img_data)
                            queue.mark_exported(item.id, [str(saved_item)])
                    zip_name = f"TNCSC_Reviewed_Batch_{fmt.upper()}.zip"
                    zip_bytes = buf.getvalue()
                    saved_zip = _write_export_file(paths, save_dir, zip_name, zip_bytes)
                    self._send(200, zip_bytes, "application/zip", download=zip_name, saved_to=str(save_dir), saved_file=str(saved_zip))

                elif path == "/api/update/apply":
                    data = json.loads(body)
                    res = updater.apply_update(str(data["download_url"]))
                    self._json(200, res)
                    threading.Timer(0.6, updater.restart_app).start()

                else:
                    self._json(404, {"error": "Not found"})
            except (ValueError, KeyError, json.JSONDecodeError) as exc:
                self._json(400, {"error": str(exc)})
            except Exception as exc:
                self._json(500, {"error": f"Server error: {exc}"})

    return StudioHandler


def main() -> None:
    parser = argparse.ArgumentParser(description=f"{APP_NAME} v{APP_VERSION}")
    parser.add_argument("--no-window", action="store_true", help="Run loopback API without native window")
    parser.add_argument("--debug", action="store_true", help="Enable WebView2 devtools for diagnostics")
    parser.add_argument("--data-dir", type=Path, default=None, help="Override %%LOCALAPPDATA%% data dir")
    args = parser.parse_args()

    paths = AppPaths(data_dir=args.data_dir)
    try:
        paths.startup_log.write_text(
            f"{APP_NAME} v{APP_VERSION}\nAPP_DIR={APP_DIR}\nDATA_DIR={paths.data_dir}\n",
            encoding="utf-8",
        )
    except OSError:
        pass
    queue = QueueManager(paths)
    worker = BackgroundOCRWorker(queue, paths)
    bridge = DesktopBridge()

    port = pick_free_port("127.0.0.1")
    url = f"http://127.0.0.1:{port}/"

    server = ThreadingHTTPServer(("127.0.0.1", port), make_handler(paths, queue, worker, bridge))
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    worker.start()

    def _shutdown() -> None:
        worker.stop()
        server.shutdown()
        os._exit(0)

    if args.no_window:
        print(f"{APP_NAME} v{APP_VERSION} serving at {url}")
        threading.Event().wait()
    else:
        launch_native_window(
            url=url,
            icon_path=ASSETS_DIR / "icon.ico",
            bridge=bridge,
            on_closed=_shutdown,
            debug=args.debug,
        )


if __name__ == "__main__":
    try:
        main()
    except Exception:
        log_path = _APP_ROOT / "startup_error.log"
        try:
            data_log = Path(os.environ.get("LOCALAPPDATA", str(_APP_ROOT))) / "TNCSC_ID_Card_Studio" / "logs" / "startup.log"
            data_log.parent.mkdir(parents=True, exist_ok=True)
            log_path = data_log
        except OSError:
            pass
        try:
            log_path.write_text(traceback.format_exc(), encoding="utf-8")
        except OSError:
            pass
        raise
