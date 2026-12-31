"""One worker at a time for a job, also after the PC stopped in the middle of it."""
import os
import time

from django.core.cache import cache


def take_job(name, seconds):
    """True when this process may do the job now; it deletes the key when done. The cache is on disk, so a lock outlives a
    crash: the lock of a process that is gone is taken over."""
    from alfred_native import parent_is_running
    def take():
        cache.set(f"{name}:since:{os.getpid()}", time.time(), seconds)  # before the lock: whoever sees the lock finds this
        return cache.add(name, os.getpid(), seconds)

    holder = cache.get(name)
    since = cache.get(f"{name}:since:{holder}")  # read first: after a restart this process may have the number of the one that is gone
    if holder is None:
        return take()
    alive = isinstance(holder, int) and parent_is_running(holder)
    if alive and since and (process_started(holder) or 0) > since + 5:
        alive = False  # Windows gave the number of the process that is gone to another program
    if alive or not cache.add(f"{name}:takeover:{holder}", 1, 60):  # one takes over, not two
        return False
    cache.delete(name)
    return take()


def process_started(pid):
    """When this process began, or None when Windows does not say."""
    if os.name != "nt":
        return None
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes, kernel.OpenProcess.restype = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD), wintypes.HANDLE
    kernel.GetProcessTimes.argtypes = (wintypes.HANDLE, *[ctypes.POINTER(wintypes.FILETIME)] * 4)
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    handle = kernel.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return None
    try:
        began, *rest = [wintypes.FILETIME() for _ in range(4)]
        if not kernel.GetProcessTimes(handle, began, *rest):
            return None
        return (began.dwHighDateTime << 32 | began.dwLowDateTime) / 1e7 - 11644473600  # Windows counts from 1601
    finally:
        kernel.CloseHandle(handle)
