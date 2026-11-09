"""Windows process ownership and deterministic desktop shutdown.

The dedicated Edge process tree belongs to a Windows Job Object. Closing the
backend process closes the job handle and terminates that tree, including any
browser utility processes. Unrelated Edge windows never enter this job.
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes as W
import json
import os
from pathlib import Path
import socket
import sys
import time
from urllib.request import Request, build_opener, ProxyHandler

PORT = 8765
URL = f"http://127.0.0.1:{PORT}"
APP_NAME = "TNCSC ID Card Studio"
IS_WINDOWS = os.name == "nt"
opener = build_opener(ProxyHandler({}))  # Never route loopback through a proxy.

if IS_WINDOWS:
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    user = ctypes.WinDLL("user32", use_last_error=True)
    for name in ("CreateJobObjectW", "OpenProcess", "CreateMutexW"):
        getattr(kernel, name).restype = W.HANDLE
    kernel.OpenProcess.argtypes = [W.DWORD, W.BOOL, W.DWORD]
    kernel.CreateJobObjectW.argtypes = [ctypes.c_void_p, W.LPCWSTR]
    kernel.CloseHandle.argtypes = [W.HANDLE]
    kernel.SetInformationJobObject.argtypes = [W.HANDLE, ctypes.c_int, ctypes.c_void_p, W.DWORD]
    kernel.AssignProcessToJobObject.argtypes = [W.HANDLE, W.HANDLE]
    kernel.IsProcessInJob.argtypes = [W.HANDLE, W.HANDLE, ctypes.POINTER(W.BOOL)]
    kernel.QueryInformationJobObject.argtypes = [W.HANDLE, ctypes.c_int, ctypes.c_void_p,
                                                 W.DWORD, ctypes.c_void_p]
    kernel.GetExitCodeProcess.argtypes = [W.HANDLE, ctypes.POINTER(W.DWORD)]
    kernel.TerminateProcess.argtypes = [W.HANDLE, W.UINT]
    kernel.GetProcessTimes.argtypes = [W.HANDLE, ctypes.c_void_p, ctypes.c_void_p,
                                      ctypes.c_void_p, ctypes.c_void_p]
    kernel.QueryFullProcessImageNameW.argtypes = [W.HANDLE, W.DWORD, W.LPWSTR, ctypes.POINTER(W.DWORD)]
    kernel.CreateMutexW.argtypes = [ctypes.c_void_p, W.BOOL, W.LPCWSTR]
    kernel.WaitForSingleObject.argtypes = [W.HANDLE, W.DWORD]
    kernel.ReleaseMutex.argtypes = [W.HANDLE]

    class STARTUPINFO(ctypes.Structure):
        _fields_ = [("cb", W.DWORD), ("lpReserved", W.LPWSTR), ("lpDesktop", W.LPWSTR),
                    ("lpTitle", W.LPWSTR), ("dwX", W.DWORD), ("dwY", W.DWORD),
                    ("dwXSize", W.DWORD), ("dwYSize", W.DWORD), ("dwXCountChars", W.DWORD),
                    ("dwYCountChars", W.DWORD), ("dwFillAttribute", W.DWORD),
                    ("dwFlags", W.DWORD), ("wShowWindow", W.WORD), ("cbReserved2", W.WORD),
                    ("lpReserved2", ctypes.c_void_p), ("hStdInput", W.HANDLE),
                    ("hStdOutput", W.HANDLE), ("hStdError", W.HANDLE)]

    class PROCESS_INFORMATION(ctypes.Structure):
        _fields_ = [("hProcess", W.HANDLE), ("hThread", W.HANDLE),
                    ("dwProcessId", W.DWORD), ("dwThreadId", W.DWORD)]

    class BASIC_LIMITS(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_longlong),
                    ("PerJobUserTimeLimit", ctypes.c_longlong), ("LimitFlags", W.DWORD),
                    ("MinimumWorkingSetSize", ctypes.c_size_t), ("MaximumWorkingSetSize", ctypes.c_size_t),
                    ("ActiveProcessLimit", W.DWORD), ("Affinity", ctypes.c_size_t),
                    ("PriorityClass", W.DWORD), ("SchedulingClass", W.DWORD)]

    class IO_COUNTERS(ctypes.Structure):
        _fields_ = [(name, ctypes.c_ulonglong) for name in
                    ("ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
                     "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]

    class EXTENDED_LIMITS(ctypes.Structure):
        _fields_ = [("BasicLimitInformation", BASIC_LIMITS), ("IoInfo", IO_COUNTERS),
                    ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                    ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]

    kernel.CreateProcessW.argtypes = [W.LPCWSTR, W.LPWSTR, ctypes.c_void_p, ctypes.c_void_p,
                                     W.BOOL, W.DWORD, ctypes.c_void_p, W.LPCWSTR,
                                     ctypes.POINTER(STARTUPINFO), ctypes.POINTER(PROCESS_INFORMATION)]
    kernel.ResumeThread.argtypes = [W.HANDLE]
    user.IsWindowVisible.argtypes = [W.HWND]
    user.GetWindowThreadProcessId.argtypes = [W.HWND, ctypes.POINTER(W.DWORD)]
    user.GetClassNameW.argtypes = [W.HWND, W.LPWSTR, ctypes.c_int]
    user.ShowWindow.argtypes = [W.HWND, ctypes.c_int]
    user.SetForegroundWindow.argtypes = [W.HWND]
    user.PostMessageW.argtypes = [W.HWND, W.UINT, W.WPARAM, W.LPARAM]
    ENUM_CALLBACK = ctypes.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)
    user.EnumWindows.argtypes = [ENUM_CALLBACK, W.LPARAM]


def process_identity(pid: int) -> dict | None:
    if not IS_WINDOWS:
        return None
    handle = kernel.OpenProcess(0x1000, False, pid)
    if not handle:
        return None
    try:
        stamps = [W.FILETIME() for _ in range(4)]
        if not kernel.GetProcessTimes(handle, *(ctypes.byref(stamp) for stamp in stamps)):
            return None
        path = ctypes.create_unicode_buffer(32768)
        size = W.DWORD(len(path))
        if not kernel.QueryFullProcessImageNameW(handle, 0, path, ctypes.byref(size)):
            return None
        return {"pid": pid, "created": (stamps[0].dwHighDateTime << 32) | stamps[0].dwLowDateTime,
                "executable": str(Path(path.value).resolve())}
    finally:
        kernel.CloseHandle(handle)


class StartupMutex:
    def __enter__(self):
        self.handle = kernel.CreateMutexW(None, False, "Local\\TNCSC_ID_Card_Studio_8765")
        if not self.handle:
            raise ctypes.WinError(ctypes.get_last_error())
        if kernel.WaitForSingleObject(self.handle, 10000) not in (0, 0x80):
            kernel.CloseHandle(self.handle)
            raise RuntimeError("Another TNCSC launch is still starting")
        return self

    def __exit__(self, *args):
        kernel.ReleaseMutex(self.handle)
        kernel.CloseHandle(self.handle)


def request_json(path, token=None, timeout=1):
    request = Request(URL + path)
    if token is not None:
        request = Request(URL + path, data=b"{}", method="POST",
                          headers={"X-App-Token": token, "Content-Type": "application/json"})
    with opener.open(request, timeout=timeout) as response:
        return json.load(response)


def port_occupied() -> bool:
    with socket.socket() as probe:
        probe.settimeout(.3)
        return probe.connect_ex(("127.0.0.1", PORT)) == 0


def listener_pid():
    """Read the Windows TCP ownership table without starting a shell."""
    api = ctypes.WinDLL("iphlpapi").GetExtendedTcpTable
    size = W.DWORD()
    api(None, ctypes.byref(size), False, 2, 3, 0)
    buffer = ctypes.create_string_buffer(size.value)
    if api(buffer, ctypes.byref(size), False, 2, 3, 0):
        return None
    import struct
    count = struct.unpack_from("I", buffer)[0]
    for index in range(count):
        status, address, port, _, _, pid = struct.unpack_from("6I", buffer, 4 + index * 24)
        if status == 2 and socket.ntohs(port & 0xFFFF) == PORT:
            return pid
    return None


def prepare_port(marker: Path, root: Path) -> bool:
    """Return False for an active instance; remove only a proven stale instance."""
    if not port_occupied():
        return True
    try:
        saved = json.loads(marker.read_text("utf-8"))
    except (OSError, ValueError):
        raise RuntimeError("Port 8765 is occupied by an unidentified service; it was left running")
    identity = process_identity(saved.get("pid", 0))
    if (not identity or identity != saved.get("identity") or saved.get("app") != APP_NAME
            or saved.get("root") != str(root.resolve()) or listener_pid() != saved.get("pid")):
        raise RuntimeError("Port 8765 ownership could not be verified; no process was stopped")
    try:
        details = request_json("/api/instance", saved["token"])
        if details.get("window_open"):
            request_json("/api/activate", saved["token"])
            return False
        request_json("/api/shutdown", saved["token"])
    except Exception:
        # Check the process creation time again immediately before termination.
        if process_identity(saved["pid"]) != identity or listener_pid() != saved["pid"]:
            raise RuntimeError("Stale process identity changed during cleanup")
        handle = kernel.OpenProcess(0x0001, False, saved["pid"])
        if handle:
            try:
                kernel.TerminateProcess(handle, 0)
            finally:
                kernel.CloseHandle(handle)
    deadline = time.monotonic() + 3
    while port_occupied() and time.monotonic() < deadline:
        time.sleep(.05)
    if port_occupied():
        raise RuntimeError("Port 8765 is still occupied after stale-instance cleanup")
    return True


class NativeBrowser:
    def __init__(self, executable: Path, profile: Path):
        import subprocess
        self.job = kernel.CreateJobObjectW(None, None)
        self.process = None
        if not self.job:
            raise ctypes.WinError(ctypes.get_last_error())
        limits = EXTENDED_LIMITS()
        limits.BasicLimitInformation.LimitFlags = 0x2000  # KILL_ON_JOB_CLOSE
        if not kernel.SetInformationJobObject(self.job, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
            self.close()
            raise ctypes.WinError(ctypes.get_last_error())
        startup = STARTUPINFO()
        startup.cb = ctypes.sizeof(startup)
        info = PROCESS_INFORMATION()
        args = [str(executable), f"--app={URL}/", "--new-window", "--no-first-run",
                "--no-default-browser-check", "--disable-background-mode",
                "--disable-background-timer-throttling", "--disable-renderer-backgrounding",
                "--disable-backgrounding-occluded-windows",
                "--disable-component-update", "--disable-sync", "--window-size=1500,950",
                f"--user-data-dir={profile}"]
        command = ctypes.create_unicode_buffer(subprocess.list2cmdline(args))
        if not kernel.CreateProcessW(str(executable), command, None, None, False,
                                     0x00000004 | 0x08000000, None, None,
                                     ctypes.byref(startup), ctypes.byref(info)):
            self.close()
            raise ctypes.WinError(ctypes.get_last_error())
        self.process, self.pid = info.hProcess, info.dwProcessId
        try:
            if not kernel.AssignProcessToJobObject(self.job, self.process):
                kernel.TerminateProcess(self.process, 1)
                raise ctypes.WinError(ctypes.get_last_error())
            if kernel.ResumeThread(info.hThread) == 0xFFFFFFFF:
                raise ctypes.WinError(ctypes.get_last_error())
        except Exception:
            self.close()
            raise
        finally:
            kernel.CloseHandle(info.hThread)

    def alive(self):
        buffer = ctypes.create_string_buffer(65536)
        if kernel.QueryInformationJobObject(self.job, 3, buffer, len(buffer), None):
            return bool(W.DWORD.from_buffer(buffer, 4).value)
        code = W.DWORD()
        return bool(self.process and kernel.GetExitCodeProcess(self.process, ctypes.byref(code))
                    and code.value == 259)

    def windows(self):
        result = []

        @ENUM_CALLBACK
        def visit(hwnd, _):
            if not user.IsWindowVisible(hwnd):
                return True
            name = ctypes.create_unicode_buffer(256)
            user.GetClassNameW(hwnd, name, len(name))
            if name.value != "Chrome_WidgetWin_1":
                return True
            pid = W.DWORD()
            user.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            handle = kernel.OpenProcess(0x1000, False, pid.value)
            if handle:
                try:
                    belongs = W.BOOL()
                    if kernel.IsProcessInJob(handle, self.job, ctypes.byref(belongs)) and belongs.value:
                        result.append(int(hwnd))
                finally:
                    kernel.CloseHandle(handle)
            return True

        user.EnumWindows(visit, 0)
        return result

    def activate(self):
        for hwnd in self.windows():
            user.ShowWindow(hwnd, 9)
            user.SetForegroundWindow(hwnd)

    def pids(self):
        buffer = ctypes.create_string_buffer(65536)
        if not kernel.QueryInformationJobObject(self.job, 3, buffer, len(buffer), None):
            return [self.pid]
        count = W.DWORD.from_buffer(buffer, 4).value
        return list((ctypes.c_size_t * count).from_buffer(buffer, 8))

    def close(self):
        if getattr(self, "job", None):
            kernel.CloseHandle(self.job)
            self.job = None
        if self.process:
            kernel.CloseHandle(self.process)
            self.process = None


def monitor_browser(browser, client, exit_fn, startup_seconds=30):
    """Window closure: <=100 ms polling interval; heartbeat fallback: 8 s."""
    start = time.monotonic()
    seen_window = False
    while True:
        windows = browser.windows()
        if not browser.alive():
            exit_fn()
            return
        if windows:
            seen_window = True
        elif seen_window:
            exit_fn()
            return
        elif time.monotonic() - start > startup_seconds:
            exit_fn()
            return
        if client["seen"] and time.monotonic() - client["last"] > 8:
            exit_fn()
            return
        time.sleep(.1)
