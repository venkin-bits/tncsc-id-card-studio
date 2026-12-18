"""Windows integration: own test processes only; never close a user's window."""
from __future__ import annotations
import json
import os
import subprocess
import sys
import tempfile
import time
import ctypes
from ctypes import wintypes as W
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from core.lifecycle import (APP_NAME, kernel, user, port_occupied, process_identity,
                            request_json, monitor_browser)


def wait_for(predicate, seconds=20):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            result = predicate()
            if result:
                return result
        except (OSError, ValueError):
            pass
        time.sleep(.05)
    raise AssertionError("Timed out waiting for lifecycle condition")


def run():
    if port_occupied():
        raise RuntimeError("Close the running app before this isolated lifecycle test")
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    env = None
    if sys.prefix != sys.base_prefix:
        # A venv's pythonw.exe is a stub that spawns the real interpreter as a child, so the server
        # PID would differ from child.pid. Start the base interpreter the way the stub does.
        env = {**os.environ, "__PYVENV_LAUNCHER__": str(pythonw)}
        pythonw = Path(sys._base_executable).with_name("pythonw.exe")
    marker = ROOT / "output" / "server.json"
    children = []
    with tempfile.TemporaryDirectory(prefix="lifecycle-", dir=ROOT / "output") as folder:
        def start(no_window=False):
            args = [str(pythonw), str(ROOT / "app.py"), "--data-dir", folder]
            if no_window:
                args.append("--no-window")
            child = subprocess.Popen(args, creationflags=subprocess.CREATE_NO_WINDOW, cwd=ROOT, env=env)
            children.append(child)
            def ready():
                if child.poll() is not None:
                    log = Path(folder) / "startup.log"
                    raise AssertionError(log.read_text() if log.exists() else "App exited early")
                saved = json.loads(marker.read_text("utf-8"))
                if saved["pid"] == child.pid and request_json("/health") == {"status": "ok", "app": APP_NAME}:
                    return saved["token"]
            return child, wait_for(ready)

        try:
            stale, token = start(no_window=True)
            desktop, token = start()
            stale.wait(timeout=5)
            assert stale.returncode == 0
            details = wait_for(lambda: (d if (d := request_json("/api/instance", token))["window_open"] else None))
            # Verify the exact launchers reuse this live server and exit themselves.
            launcher = subprocess.Popen(["wscript.exe", "//B", "//Nologo", str(ROOT / "TNCSC_ID_Card.vbs")],
                                         creationflags=subprocess.CREATE_NO_WINDOW)
            launcher.wait(timeout=5)
            time.sleep(1)
            assert request_json("/api/instance", token)["pid"] == desktop.pid
            identities = {pid: identity for pid in details["browser_pids"]
                          if (identity := process_identity(pid))}
            started = time.monotonic()
            for hwnd in details["windows"]:
                assert user.PostMessageW(hwnd, 0x10, 0, 0)  # WM_CLOSE, only this test's windows
            desktop.wait(timeout=4)
            elapsed = time.monotonic() - started
            wait_for(lambda: not port_occupied(), 3)
            wait_for(lambda: all(process_identity(pid) != identity for pid, identity in identities.items()), 5)
            print(f"Stale replacement, silent VBS reuse, window close: OK ({elapsed:.3f}s)")

            desktop, token = start()
            details = wait_for(lambda: (d if (d := request_json("/api/instance", token))["window_open"] else None))
            identities = {pid: identity for pid in details["browser_pids"]
                          if (identity := process_identity(pid))}
            window_pid = W.DWORD()
            assert user.GetWindowThreadProcessId(details["windows"][0], ctypes.byref(window_pid))
            handle = kernel.OpenProcess(1, False, window_pid.value)
            assert handle, f"Unable to open test-owned Edge window process {window_pid.value}"
            try:
                if not kernel.TerminateProcess(handle, 0):
                    # Edge can replace a short-lived window process between query and kill.
                    assert user.PostMessageW(details["windows"][0], 0x10, 0, 0)
            finally:
                kernel.CloseHandle(handle)
            desktop.wait(timeout=4)
            wait_for(lambda: not port_occupied(), 3)
            wait_for(lambda: all(process_identity(pid) != identity for pid, identity in identities.items()), 5)
            print("Edge process termination and entire owned browser tree cleanup: OK")

            class Browser:
                def windows(self): return [1]
                def alive(self): return True
            ended = []
            monitor_browser(Browser(), {"seen": True, "last": time.monotonic() - 9},
                            lambda: ended.append(True))
            assert ended
            print("Heartbeat loss fallback: OK; no test server remains on 8765")
        finally:
            for child in children:
                if child.poll() is None:
                    child.terminate()
                    child.wait(timeout=5)
            if marker.exists():
                saved = json.loads(marker.read_text("utf-8"))
                if saved["pid"] in {child.pid for child in children}:
                    marker.unlink()


if __name__ == "__main__":
    run()
