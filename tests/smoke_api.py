"""Exercise the running local server without printing employee data."""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from urllib.request import Request, urlopen

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
if len(sys.argv) > 1 and sys.argv[1] == "--self-hosted":
    import threading
    from http.server import ThreadingHTTPServer
    import app

    server = ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_port}"
else:
    base = sys.argv[1].rstrip("/")
html = urlopen(base + "/").read().decode()
token = re.search(r'window.APP_TOKEN = "([^"]+)"', html).group(1)


def post(path: str, data: bytes, filename: str | None = None):
    headers = {"X-App-Token": token}
    if filename:
        headers["X-Filename"] = filename
    else:
        headers["Content-Type"] = "application/json"
    with urlopen(Request(base + path, data=data, headers=headers, method="POST")) as response:
        return json.load(response)


imported = post("/api/import", b"", "__sample__")
assert imported["has_scan"]
assert imported["record"]["photo_path"] and imported["record"]["signature_path"]
extracted = post("/api/extract", b'{"mode":"local"}')
assert extracted["extraction"]["method"] == "local"
preview = post("/api/preview", json.dumps(extracted["record"]).encode())
assert preview["front"].startswith("data:image/png;base64,")
assert preview["back"].startswith("data:image/png;base64,")
print("API import, crop, local extraction, and two-sided preview: OK")
print("Text bounds:", extracted["extraction"].get("bounds_method"))
print("Local OCR:", extracted["extraction"].get("warning"))
if "server" in globals():
    server.shutdown()
