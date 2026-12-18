"""Loopback desktop server for the TNCSC operator application."""
from __future__ import annotations

import argparse
import io
import json
import os
import re
import secrets
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

from PIL import Image

from core.card_generator import pdf_bytes, png_bytes, render_back, render_front
from core.cropper import (DEFAULT_PHOTO, DEFAULT_SIGNATURE, detect_photo_crop,
                          detect_signature_crop, load_scan, normalize_scan,
                          save_photo, save_signature, save_uploaded_media)
from core.extractor import extract_local
from core import groq_check
from core.lifecycle import (APP_NAME, PORT, NativeBrowser, StartupMutex,
                            monitor_browser, prepare_port, process_identity)
from schema import coerce_record, empty_record, normalize_record, validate_record

ROOT = Path(__file__).resolve().parent
OUTPUT = ROOT / "output"
SAMPLE = ROOT / "inputs" / "e.jpeg"
TOKEN = secrets.token_urlsafe(32)
lock = threading.RLock()
client = {"seen": False, "last": 0.0}
def _default_regions() -> dict:
    return json.loads((ROOT / "config" / "regions.json").read_text("utf-8"))


state = {"record": empty_record(), "scan": None, "photo_crop": list(DEFAULT_PHOTO),
         "signature_crop": list(DEFAULT_SIGNATURE), "extraction": {}, "card_color": "blue",
         "regions": _default_regions(), "generation": 0}


def _replace_file(src: Path, dst: Path) -> None:
    for attempt in range(4):
        try:
            src.replace(dst)
            return
        except PermissionError:
            if attempt == 3:
                raise
            time.sleep(0.02 * (attempt + 1))


def _save_state() -> None:
    OUTPUT.mkdir(exist_ok=True)
    values = {"current.json": state["record"], "session.json": {
        "photo_crop": state["photo_crop"], "signature_crop": state["signature_crop"],
        "extraction": state["extraction"], "card_color": state["card_color"],
        "regions": state.get("regions") or _default_regions()}}
    for name, value in values.items():
        temporary = OUTPUT / (name + ".tmp")
        temporary.write_text(json.dumps(value, indent=2, ensure_ascii=False), encoding="utf-8")
        _replace_file(temporary, OUTPUT / name)


def _load_state() -> None:
    record_path = OUTPUT / "current.json"
    scan_path = OUTPUT / "scan.png"
    if record_path.exists():
        try:
            state["record"] = coerce_record(json.loads(record_path.read_text("utf-8")))
        except (ValueError, json.JSONDecodeError):
            pass
    if scan_path.exists():
        with Image.open(scan_path) as image:
            state["scan"] = image.copy()
    session_path = OUTPUT / "session.json"
    if session_path.exists():
        try:
            session = json.loads(session_path.read_text("utf-8"))
            for key in ("photo_crop", "signature_crop"):
                state[key] = session.get(key, state[key])
            state["extraction"] = session.get("extraction", {})
            state["card_color"] = session.get("card_color", state["card_color"])
            state["regions"] = session.get("regions", state.get("regions") or _default_regions())
        except (ValueError, KeyError):
            pass


def _groq_key() -> str:
    """Optional Groq key: environment first, then the local settings file written by the UI."""
    try:
        saved = json.loads((OUTPUT / "groq.json").read_text("utf-8")).get("api_key", "")
    except (OSError, ValueError):
        saved = ""
    return os.environ.get("GROQ_API_KEY", "").strip() or str(saved).strip()


def _state_payload() -> dict:
    return {"record": state["record"], "photo_crop": state["photo_crop"],
            "signature_crop": state["signature_crop"], "extraction": state["extraction"],
            "card_color": state["card_color"],
            "has_scan": state["scan"] is not None, "has_sample": SAMPLE.exists(),
            "regions": state.get("regions") or _default_regions(),
            "groq": bool(_groq_key()),
            "issues": validate_record(state["record"])}


class Handler(BaseHTTPRequestHandler):
    server_version = "TNCSCDesktop/1.0"

    def log_message(self, format: str, *args) -> None:
        pass

    def _response(self, status: int, body: bytes, content_type: str,
                  download: str | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        if download:
            self.send_header("Content-Disposition", f'attachment; filename="{download}"')
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status: int, value: dict) -> None:
        self._response(status, json.dumps(value, ensure_ascii=False).encode(), "application/json")

    def _allowed(self, mutation: bool = False) -> bool:
        host = self.headers.get("Host", "")
        if host not in {f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}"}:
            return False
        if mutation:
            origin = self.headers.get("Origin", "")
            if origin and origin not in {f"http://127.0.0.1:{self.server.server_port}",
                                         f"http://localhost:{self.server.server_port}"}:
                return False
            return secrets.compare_digest(self.headers.get("X-App-Token", ""), TOKEN)
        return True

    def _body(self) -> bytes:
        length = int(self.headers.get("Content-Length", "0"))
        if length > 25 * 1024 * 1024 or length < 0:
            raise ValueError("Request is too large")
        return self.rfile.read(length)

    def do_GET(self) -> None:
        if not self._allowed():
            self._json(403, {"error": "Forbidden"})
            return
        path = urlparse(self.path).path
        if path == "/":
            client["seen"], client["last"] = True, time.monotonic()
            html = (ROOT / "ui" / "index.html").read_text("utf-8").replace("__APP_TOKEN__", TOKEN)
            self._response(200, html.encode(), "text/html; charset=utf-8")
        elif path == "/health":
            self._json(200, {"status": "ok", "app": APP_NAME})
        elif path == "/assets/logo.png":
            logo = ROOT / "assets" / "logo.png"
            if not logo.exists():
                logo = ROOT / "assets" / "tncsc_logo.png"
            self._response(200, logo.read_bytes(), "image/png")
        elif path == "/assets/tncsc_logo.png":
            self._response(200, (ROOT / "assets" / "tncsc_logo.png").read_bytes(), "image/png")
        elif path.startswith("/assets/card/"):
            name = Path(path).name
            target = (ROOT / "assets" / "card" / name).resolve()
            if path != f"/assets/card/{name}" or target.parent != (ROOT / "assets" / "card").resolve() or not target.is_file():
                self._json(404, {"error": "Asset not found"})
                return
            mime = "image/jpeg" if target.suffix.lower() in {".jpg", ".jpeg"} else "image/png"
            self._response(200, target.read_bytes(), mime)
        elif path in {"/ui/app.js", "/ui/style.css"}:
            suffix = Path(path).name
            self._response(200, (ROOT / "ui" / suffix).read_bytes(),
                           "text/javascript; charset=utf-8" if suffix.endswith(".js") else "text/css; charset=utf-8")
        elif path == "/api/state":
            with lock:
                self._json(200, _state_payload())
        elif path in {"/api/media/scan", "/api/media/photo", "/api/media/signature"}:
            filename = {"/api/media/scan": "scan.png", "/api/media/photo": "photo.png",
                        "/api/media/signature": "signature.png"}[path]
            target = OUTPUT / filename
            if target.exists():
                self._response(200, target.read_bytes(), "image/png")
            else:
                self._json(404, {"error": "Image unavailable"})
        else:
            self._json(404, {"error": "Not found"})

    def do_POST(self) -> None:
        if not self._allowed(mutation=True):
            length = int(self.headers.get("Content-Length", "0") or 0)
            if 0 < length <= 4096:
                self.rfile.read(length)
            self._json(403, {"error": "Forbidden"})
            return
        try:
            body = self._body()
            path = urlparse(self.path).path
            if path == "/api/heartbeat":
                client["seen"], client["last"] = True, time.monotonic()
                self._json(200, {"status": "ok"})
            elif path == "/api/instance":
                browser = getattr(self.server, "browser", None)
                self._json(200, {"app": APP_NAME, "pid": os.getpid(),
                                "window_open": bool(browser and browser.windows()),
                                "windows": browser.windows() if browser else [],
                                "browser_pid": browser.pid if browser else None,
                                "browser_pids": browser.pids() if browser else []})
            elif path == "/api/activate":
                browser = getattr(self.server, "browser", None)
                if browser:
                    browser.activate()
                self._json(200, {"status": "ok"})
            elif path == "/api/shutdown":
                self._json(200, {"status": "stopping"})
                callback = getattr(self.server, "exit_callback", None)
                if callback:
                    threading.Timer(.05, callback).start()
            elif path == "/api/import":
                filename = self.headers.get("X-Filename", "scan.jpg")
                if filename == "__sample__":
                    if not SAMPLE.exists():
                        raise ValueError("Sample form is unavailable")
                    body, filename = SAMPLE.read_bytes(), SAMPLE.name
                image = normalize_scan(load_scan(body, filename))
                with lock:
                    OUTPUT.mkdir(exist_ok=True)
                    image.save(OUTPUT / "scan.png", format="PNG")
                    state["scan"] = image
                    state["record"] = empty_record()
                    state["photo_crop"] = list(detect_photo_crop(image))
                    state["signature_crop"] = list(detect_signature_crop(image))
                    state["extraction"] = {}
                    state["card_color"] = "blue"
                    state["regions"] = _default_regions()
                    state["generation"] += 1  # invalidates any extraction already in flight
                    self._regenerate_crops(allow_empty_signature=True)
                    _save_state()
                    self._json(200, _state_payload())
            elif path == "/api/crops":
                data = json.loads(body)
                with lock:
                    if state["scan"] is None:
                        raise ValueError("Import a form first")
                    previous = {key: state[key] for key in ("photo_crop", "signature_crop")}
                    candidates = {}
                    for key in previous:
                        box = data[key]
                        if not isinstance(box, list) or len(box) != 4:
                            raise ValueError("Invalid crop coordinates")
                        candidates[key] = [float(value) for value in box]
                    state.update(candidates)
                    try:
                        self._regenerate_crops()
                    except Exception:
                        state.update(previous)
                        raise
                    _save_state()
                    self._json(200, _state_payload())
            elif path == "/api/media/replace":
                kind = self.headers.get("X-Kind", "").strip().lower()
                if kind not in {"photo", "signature"}:
                    raise ValueError("Specify X-Kind as photo or signature")
                with lock:
                    OUTPUT.mkdir(exist_ok=True)
                    tmp = OUTPUT / f"{kind}.tmp.png"
                    dst = OUTPUT / f"{kind}.png"
                    save_uploaded_media(body, kind, tmp)
                    _replace_file(tmp, dst)
                    state["record"][f"{kind}_path"] = str(dst.resolve())
                    _save_state()
                    self._json(200, _state_payload())
            elif path == "/api/extract":
                with lock:
                    if state["scan"] is None:
                        raise ValueError("Import a form first")
                    scan, generation = state["scan"].copy(), state["generation"]
                    initial_sig = list(state["signature_crop"])
                # OCR runs with the lock released so UI polling stays responsive.
                record, metadata = extract_local(scan)
                if key := _groq_key():
                    record, metadata = groq_check.recheck(scan, record, metadata, key)
                with lock:
                    if state["generation"] != generation:
                        raise ValueError("A new form was imported during extraction; extract again")
                    if "regions" in metadata:
                        state["regions"] = metadata["regions"]
                        refined_sig = metadata["regions"].get("signature_path")
                        if refined_sig and state["signature_crop"] == initial_sig:
                            state["signature_crop"] = list(refined_sig)
                            self._regenerate_crops(allow_empty_signature=True)
                    record["photo_path"] = state["record"]["photo_path"]
                    record["signature_path"] = state["record"]["signature_path"]
                    state["record"] = record
                    if "PACKER" in record["designation"].upper():
                        state["card_color"] = "green"
                    state["extraction"] = metadata
                    _save_state()
                    self._json(200, _state_payload())
            elif path == "/api/groq-key":
                key = str(json.loads(body).get("key", "")).strip()
                if key and not re.fullmatch(r"[A-Za-z0-9_\-]{20,200}", key):
                    raise ValueError("That does not look like a Groq API key")
                with lock:
                    target = OUTPUT / "groq.json"
                    if key:
                        OUTPUT.mkdir(exist_ok=True)
                        target.write_text(json.dumps({"api_key": key}), "utf-8")
                    else:
                        target.unlink(missing_ok=True)
                    self._json(200, _state_payload())
            elif path == "/api/save":
                data = json.loads(body)
                with lock:
                    incoming = normalize_record(data)
                    # Asset paths are generated internally, never accepted from the UI.
                    for key in ("photo_path", "signature_path"):
                        incoming[key] = state["record"][key]
                    state["record"] = incoming
                    if "PACKER" in incoming["designation"].upper():
                        state["card_color"] = "green"
                    _save_state()
                    self._json(200, _state_payload())
            elif path == "/api/color":
                requested = json.loads(body).get("card_color")
                if requested not in {"green", "blue", "red"}:
                    raise ValueError("Choose green, blue or red")
                with lock:
                    designation = str(json.loads(body).get(
                        "designation", state["record"]["designation"])).upper()
                    state["card_color"] = "green" if "PACKER" in designation else requested
                    _save_state()
                    self._json(200, _state_payload())
            elif path == "/api/preview":
                data = json.loads(body)
                with lock:
                    incoming = coerce_record(data.get("record", data))
                    for key in ("photo_path", "signature_path"):
                        incoming[key] = state["record"][key]
                    card_color = data.get("card_color", state["card_color"]) if "record" in data else state["card_color"]
                    if card_color not in {"green", "blue", "red"}:
                        raise ValueError("Choose green, blue or red")
                    if "PACKER" in incoming["designation"].upper():
                        card_color = "green"
                    front = png_bytes(render_front(incoming, OUTPUT, card_color))
                    back = png_bytes(render_back(incoming, OUTPUT, card_color))
                self._json(200, {"front": "data:image/png;base64," + __import__("base64").b64encode(front).decode(),
                                 "back": "data:image/png;base64," + __import__("base64").b64encode(back).decode(),
                                 "card_color": card_color})
            elif path == "/api/export":
                data = json.loads(body)
                kind = data.get("kind")
                with lock:
                    issues = validate_record(state["record"])
                    if issues:
                        self._json(422, {"error": "Correct the highlighted fields before export", "issues": issues})
                        return
                    color = state["card_color"]
                    if "PACKER" in state["record"]["designation"].upper():
                        color = state["card_color"] = "green"
                    front = render_front(state["record"], OUTPUT, color)
                    back = render_back(state["record"], OUTPUT, color)
                    if kind == "pdf":
                        payload, mimetype, filename = pdf_bytes(front, back), "application/pdf", "TNCSC_ID_Card.pdf"
                    elif kind == "front_png":
                        payload, mimetype, filename = png_bytes(front), "image/png", "TNCSC_ID_Card_Front.png"
                    elif kind == "back_png":
                        payload, mimetype, filename = png_bytes(back), "image/png", "TNCSC_ID_Card_Back.png"
                    else:
                        raise ValueError("Unknown export type")
                    (OUTPUT / filename).write_bytes(payload)
                self._response(200, payload, mimetype, filename)
            else:
                self._json(404, {"error": "Not found"})
        except (ValueError, KeyError, json.JSONDecodeError) as exc:
            self._json(400, {"error": str(exc)})
        except Exception as exc:
            self._json(500, {"error": f"Operation failed: {exc}"})

    def _regenerate_crops(self, allow_empty_signature: bool = False) -> None:
        save_photo(state["scan"], tuple(state["photo_crop"]), OUTPUT / "photo.tmp.png")
        _replace_file(OUTPUT / "photo.tmp.png", OUTPUT / "photo.png")
        state["record"]["photo_path"] = str((OUTPUT / "photo.png").resolve())
        try:
            save_signature(state["scan"], tuple(state["signature_crop"]), OUTPUT / "signature.tmp.png")
            _replace_file(OUTPUT / "signature.tmp.png", OUTPUT / "signature.png")
            state["record"]["signature_path"] = str((OUTPUT / "signature.png").resolve())
        except ValueError:
            if not allow_empty_signature:
                raise
            (OUTPUT / "signature.tmp.png").unlink(missing_ok=True)
            (OUTPUT / "signature.png").unlink(missing_ok=True)
            state["record"]["signature_path"] = ""


def _edge_path() -> Path | None:
    for candidate in (Path("C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe"),
                      Path("C:/Program Files/Microsoft/Edge/Application/msedge.exe")):
        if candidate.is_file():
            return candidate
    return None


def main() -> None:
    global OUTPUT
    parser = argparse.ArgumentParser()
    parser.add_argument("--no-window", action="store_true", help="Serve for diagnostics without opening Edge")
    parser.add_argument("--data-dir", type=Path, default=OUTPUT, help="Local session directory")
    args = parser.parse_args()
    OUTPUT = args.data_dir.resolve()
    OUTPUT.mkdir(parents=True, exist_ok=True)
    # One marker per installation, including diagnostic sessions.
    marker = ROOT / "output" / "server.json"
    marker.parent.mkdir(exist_ok=True)
    def exit_now():
        try:
            saved = json.loads(marker.read_text("utf-8"))
            if saved.get("token") == TOKEN:
                marker.unlink(missing_ok=True)
        finally:
            os._exit(0)  # Closing the Job handle also ends all owned Edge children.

    browser = None
    with StartupMutex():
        if not prepare_port(marker, ROOT):
            return
        _load_state()
        server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
        server.daemon_threads = True
        server.exit_callback = exit_now
        server.browser = None
        marker.write_text(json.dumps({"app": APP_NAME, "root": str(ROOT),
                                      "pid": os.getpid(), "identity": process_identity(os.getpid()),
                                      "token": TOKEN}), encoding="utf-8")
        threading.Thread(target=server.serve_forever, daemon=True).start()
        if not args.no_window:
            edge = _edge_path()
            if edge is None:
                raise RuntimeError("Microsoft Edge is required for the desktop window")
            browser = NativeBrowser(edge, OUTPUT / "browser-profile")
            server.browser = browser
    if browser:
        monitor_browser(browser, client, exit_now)
    else:
        threading.Event().wait()


if __name__ == "__main__":
    try:
        main()
    except Exception:
        import traceback
        OUTPUT.mkdir(parents=True, exist_ok=True)
        (OUTPUT / "startup.log").write_text(traceback.format_exc(), encoding="utf-8")
        if sys.stderr:
            traceback.print_exc()
        else:
            import ctypes
            ctypes.windll.user32.MessageBoxW(0, f"Unable to start. See {OUTPUT / 'startup.log'}",
                                           APP_NAME, 16)
        sys.exit(1)
