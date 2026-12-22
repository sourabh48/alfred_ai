"""How busy the graphics card is, from Windows' own performance counters (any make of card, no extra package). Read-only.

Task Manager's rule: a card's use is that of its busiest engine, each engine being the sum over the programs using it.
Anything Windows does not report is None, which Home shows as Unknown."""
import ctypes
import re
import sys
import threading
import time

_lock = threading.Lock()
_query = None  # (query, engine counter, memory counter); kept open, because use is the change between two readings
DOUBLE, MORE_DATA = 0x200, 0x800007D2


class _Value(ctypes.Structure):
    _fields_ = [("status", ctypes.c_ulong), ("value", ctypes.c_double)]


class _Item(ctypes.Structure):
    _fields_ = [("name", ctypes.c_wchar_p), ("value", _Value)]


def busiest(engines: list[tuple[str, float]]) -> tuple[str | None, int | None]:
    """(card id, percent) of the busiest engine; names look like pid_1_luid_0x0_0x10e5e_phys_0_eng_0_engtype_3D."""
    totals = {}
    for name, value in engines:
        if match := re.search(r"(luid_\w+?_phys_\d+)_(eng_\d+)", name.lower()):
            totals[match.groups()] = totals.get(match.groups(), 0) + value
    if not totals:
        return None, None
    (card, _engine), value = max(totals.items(), key=lambda item: item[1])
    return card, min(100, round(value))


def _read(pdh, counter) -> list[tuple[str, float]]:
    size, count = ctypes.c_ulong(0), ctypes.c_ulong(0)
    code = pdh.PdhGetFormattedCounterArrayW(counter, DOUBLE, ctypes.byref(size), ctypes.byref(count), None)
    if code & 0xFFFFFFFF != MORE_DATA:
        return []
    room = ctypes.create_string_buffer(size.value)
    if pdh.PdhGetFormattedCounterArrayW(counter, DOUBLE, ctypes.byref(size), ctypes.byref(count), room):
        return []
    items = ctypes.cast(room, ctypes.POINTER(_Item))
    return [(items[i].name, items[i].value.value) for i in range(count.value) if items[i].value.status in (0, 1)]


def _total_bytes() -> int | None:
    """Dedicated memory of the largest card, from its driver's own registry entry."""
    import winreg
    base, best = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}", None
    for number in range(8):
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, rf"{base}\{number:04d}") as key:
                value = winreg.QueryValueEx(key, "HardwareInformation.qwMemorySize")[0]
        except OSError:
            continue
        if isinstance(value, int):
            best = max(best or 0, value)
    return best


def read() -> dict:
    """{"use": percent, "used_gb": n, "total_gb": n}, each None when unknown."""
    global _query
    unknown = {"use": None, "used_gb": None, "total_gb": None}
    if sys.platform != "win32":
        return unknown
    try:
        with _lock:
            pdh = ctypes.WinDLL("pdh")
            pdh.PdhAddEnglishCounterW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_size_t, ctypes.c_void_p]
            pdh.PdhGetFormattedCounterArrayW.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
            pdh.PdhCollectQueryData.argtypes = [ctypes.c_void_p]
            if _query is None:
                query, engine, memory = ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_void_p()
                if (pdh.PdhOpenQueryW(None, 0, ctypes.byref(query))
                        or pdh.PdhAddEnglishCounterW(query, r"\GPU Engine(*)\Utilization Percentage", 0, ctypes.byref(engine))
                        or pdh.PdhAddEnglishCounterW(query, r"\GPU Adapter Memory(*)\Dedicated Usage", 0, ctypes.byref(memory))):
                    return unknown
                pdh.PdhCollectQueryData(query)
                time.sleep(.25)  # use is the change between two readings, so the very first call takes both
                _query = (query, engine, memory)
            query, engine, memory = _query
            if pdh.PdhCollectQueryData(query):
                return unknown
            use = busiest(_read(pdh, engine))[1]
            held = [value for _name, value in _read(pdh, memory)]
        total = _total_bytes()
        return {"use": use, "used_gb": round(max(held) / 2**30, 1) if held else None, "total_gb": round(total / 2**30, 1) if total else None}
    except (OSError, AttributeError, ValueError):
        return unknown
