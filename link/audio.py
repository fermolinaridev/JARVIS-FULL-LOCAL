"""Saída de áudio do Windows pela API oficial Core Audio (ctypes puro, sem dependência nova).

Lê nome do dispositivo padrão, volume e mudo; define o volume exato.
"""
from __future__ import annotations

import ctypes
import sys
import threading
import time
import uuid
from typing import Any

_lock = threading.Lock()
_cache: tuple[float, dict[str, Any] | None] = (-1e9, None)


class _GUID(ctypes.Structure):
    _fields_ = [("b", ctypes.c_ubyte * 16)]


def _guid(text: str) -> _GUID:
    return _GUID((ctypes.c_ubyte * 16)(*uuid.UUID(text).bytes_le))


class _PKEY(ctypes.Structure):
    _fields_ = [("fmtid", _GUID), ("pid", ctypes.c_ulong)]


class _PROPVARIANT(ctypes.Structure):
    _fields_ = [("vt", ctypes.c_ushort), ("r", ctypes.c_ushort * 3), ("p", ctypes.c_void_p), ("p2", ctypes.c_void_p)]


def _method(obj: ctypes.c_void_p, index: int, restype: Any, types: tuple) -> Any:
    vtbl = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    return ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *types)(vtbl[index])


def _call(obj: ctypes.c_void_p, index: int, *args: Any, types: tuple = ()) -> None:
    hr = _method(obj, index, ctypes.c_long, types)(obj, *args)
    if hr < 0:
        raise OSError(f"Core Audio 0x{hr & 0xFFFFFFFF:08x}")


def _endpoint(set_percent: int | None) -> dict[str, Any]:
    vp, pp = ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)
    ole = ctypes.windll.ole32
    init = ole.CoInitializeEx(None, 0)
    enum, dev, vol, props = vp(), vp(), vp(), vp()
    try:
        hr = ole.CoCreateInstance(ctypes.byref(_guid("BCDE0395-E52F-467C-8E3D-C4579291692E")), None, 23,
                                  ctypes.byref(_guid("A95664D2-9614-4F35-A746-DE8DB63617E6")), ctypes.byref(enum))
        if hr < 0:
            raise OSError("Core Audio indisponível")
        _call(enum, 4, 0, 1, ctypes.byref(dev), types=(ctypes.c_int, ctypes.c_int, pp))  # saída padrão, multimídia
        _call(dev, 3, ctypes.byref(_guid("5CDF2C82-841E-4546-9722-0CF74078229A")), 23, None, ctypes.byref(vol),
              types=(ctypes.POINTER(_GUID), ctypes.c_ulong, vp, pp))
        if set_percent is not None:
            _call(vol, 7, set_percent / 100.0, None, types=(ctypes.c_float, vp))
        level, muted = ctypes.c_float(), ctypes.c_int()
        _call(vol, 9, ctypes.byref(level), types=(ctypes.POINTER(ctypes.c_float),))
        _call(vol, 15, ctypes.byref(muted), types=(ctypes.POINTER(ctypes.c_int),))
        name = None
        _call(dev, 4, 0, ctypes.byref(props), types=(ctypes.c_ulong, pp))
        key, var = _PKEY(_guid("A45C254E-DF1C-4EFD-8020-67D146A850E0"), 14), _PROPVARIANT()
        _call(props, 5, ctypes.byref(key), ctypes.byref(var),
              types=(ctypes.POINTER(_PKEY), ctypes.POINTER(_PROPVARIANT)))
        if var.vt == 31 and var.p:  # VT_LPWSTR
            name = ctypes.wstring_at(var.p)[:80]
        ole.PropVariantClear(ctypes.byref(var))
        return {"device": name, "volume": round(level.value * 100), "muted": bool(muted.value)}
    finally:
        for o in (props, vol, dev, enum):
            if o:
                _method(o, 2, ctypes.c_ulong, ())(o)  # Release
        if init >= 0:
            ole.CoUninitialize()


def output(max_age: float = 1.0) -> dict[str, Any] | None:
    """{"device", "volume", "muted"} ou None (sem saída de áudio ou fora do Windows)."""
    global _cache
    if sys.platform != "win32":
        return None
    with _lock:
        if time.monotonic() - _cache[0] >= max_age:
            try:
                _cache = (time.monotonic(), _endpoint(None))
            except OSError:
                _cache = (time.monotonic(), None)
        return _cache[1]


def set_volume(percent: int) -> dict[str, Any] | None:
    global _cache
    if sys.platform != "win32":
        return None
    with _lock:
        try:
            now = _endpoint(max(0, min(int(percent), 100)))
        except OSError:
            return None
        _cache = (time.monotonic(), now)
        return now
