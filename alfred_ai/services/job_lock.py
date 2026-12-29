"""One worker at a time for a job, also after the PC stopped in the middle of it."""
import os

from django.core.cache import cache


def take_job(name, seconds):
    """True when this process may do the job now; it deletes the key when done. The cache is on disk, so a lock outlives a
    crash: the lock of a process that is gone is taken over."""
    from alfred_native import parent_is_running
    if cache.add(name, os.getpid(), seconds):
        return True
    holder = cache.get(name)
    if (isinstance(holder, int) and parent_is_running(holder)) or not cache.add(f"{name}:takeover:{holder}", 1, 60):  # one takes over, not two
        return False
    cache.delete(name)
    return cache.add(name, os.getpid(), seconds)
