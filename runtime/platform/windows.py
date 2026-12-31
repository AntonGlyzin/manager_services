"""Windows-специфика управления дочерними процессами.

- Job Object с ``KILL_ON_JOB_CLOSE``: если веб-приложение закрыли аварийно,
  ОС завершит все дочерние процессы и отпустит файлы БД/логов;
- ``taskkill /T /F``: завершение дерева процессов (venv-лаунчер запускает
  второй процесс базового Python, обычный ``terminate()`` убил бы только
  лаунчер);
- ``CREATE_NO_WINDOW``: не показывать консольные окна дочерних процессов.

На других ОС функции-заглушки: Job Object и taskkill недоступны.
"""

from __future__ import annotations

import os
import subprocess
import threading

CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

if os.name == "nt":
    import ctypes
    from ctypes import wintypes

    _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000
    _JOB_OBJECT_EXTENDED_LIMIT_INFORMATION = 9
    _PROCESS_SET_QUOTA = 0x0100
    _PROCESS_TERMINATE = 0x0001

    class _JobBasicLimitInfo(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_longlong),
            ("PerJobUserTimeLimit", ctypes.c_longlong),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class _IoCounters(ctypes.Structure):
        _fields_ = [
            ("ReadOperationCount", ctypes.c_ulonglong),
            ("WriteOperationCount", ctypes.c_ulonglong),
            ("OtherOperationCount", ctypes.c_ulonglong),
            ("ReadTransferCount", ctypes.c_ulonglong),
            ("WriteTransferCount", ctypes.c_ulonglong),
            ("OtherTransferCount", ctypes.c_ulonglong),
        ]

    class _JobExtendedLimitInfo(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", _JobBasicLimitInfo),
            ("IoInfo", _IoCounters),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    _job_lock = threading.Lock()
    _job_handle = None

    def _setup_kernel32():
        """Настроить типы WinAPI-функций (64-битные HANDLE иначе обрезаются)."""
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateJobObjectW.argtypes = [wintypes.LPVOID, wintypes.LPCWSTR]
        k32.CreateJobObjectW.restype = wintypes.HANDLE
        k32.SetInformationJobObject.argtypes = [
            wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD,
        ]
        k32.SetInformationJobObject.restype = wintypes.BOOL
        k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k32.OpenProcess.restype = wintypes.HANDLE
        k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        k32.AssignProcessToJobObject.restype = wintypes.BOOL
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        k32.CloseHandle.restype = wintypes.BOOL
        return k32

    def _get_job_handle():
        """Создать (один раз на процесс) Job Object с KILL_ON_JOB_CLOSE."""
        global _job_handle
        with _job_lock:
            if _job_handle is not None:
                return _job_handle
            try:
                k32 = _setup_kernel32()
                handle = k32.CreateJobObjectW(None, None)
                if not handle:
                    return None
                info = _JobExtendedLimitInfo()
                info.BasicLimitInformation.LimitFlags = (
                    _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
                )
                ok = k32.SetInformationJobObject(
                    handle,
                    _JOB_OBJECT_EXTENDED_LIMIT_INFORMATION,
                    ctypes.byref(info),
                    ctypes.sizeof(info),
                )
                if not ok:
                    k32.CloseHandle(handle)
                    return None
                _job_handle = handle
            except Exception:  # noqa: BLE001 — без Job Object работаем без страховки
                return None
            return _job_handle

    def assign_to_job(proc: subprocess.Popen) -> None:
        """Привязать дочерний процесс к Job Object (умрёт вместе с вебом)."""
        try:
            job = _get_job_handle()
            if not job:
                return
            k32 = _setup_kernel32()
            hproc = k32.OpenProcess(
                _PROCESS_SET_QUOTA | _PROCESS_TERMINATE, False, int(proc.pid)
            )
            if not hproc:
                return
            try:
                k32.AssignProcessToJobObject(job, hproc)
            finally:
                k32.CloseHandle(hproc)
        except Exception:  # noqa: BLE001 — страховка не должна ломать запуск
            pass

    def kill_process_tree(pid: int, timeout: float = 5.0) -> None:
        """Убить процесс вместе с дочерними (``taskkill /T /F``)."""
        try:
            subprocess.run(
                ["taskkill", "/PID", str(pid), "/T", "/F"],
                capture_output=True,
                timeout=timeout,
                creationflags=CREATE_NO_WINDOW,
            )
        except Exception:  # noqa: BLE001 — если taskkill недоступен, сработает fallback
            pass

else:  # pragma: no cover — не-Windows заглушки

    def assign_to_job(proc: subprocess.Popen) -> None:
        return None

    def kill_process_tree(pid: int, timeout: float = 5.0) -> None:
        return None
