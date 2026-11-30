"""Memoria física disponible del sistema, sin dependencias nuevas (A05.1).

Se usa **una vez al arrancar** para decidir si cabe BGE-M3 en el proceso. No es un
vigilante continuo ni libera nada: solo lee. Devuelve ``None`` si la plataforma no
permite leerlo, y quien llama decide qué hacer (no cargar es lo seguro).
"""

from __future__ import annotations

import ctypes
import sys
from pathlib import Path


class _MemoryStatusEx(ctypes.Structure):
    _fields_ = [  # noqa: RUF012 - estructura de la API de Windows
        ("dwLength", ctypes.c_ulong),
        ("dwMemoryLoad", ctypes.c_ulong),
        ("ullTotalPhys", ctypes.c_ulonglong),
        ("ullAvailPhys", ctypes.c_ulonglong),
        ("ullTotalPageFile", ctypes.c_ulonglong),
        ("ullAvailPageFile", ctypes.c_ulonglong),
        ("ullTotalVirtual", ctypes.c_ulonglong),
        ("ullAvailVirtual", ctypes.c_ulonglong),
        ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
    ]


def available_mb() -> int | None:
    """RAM física disponible en MiB, o ``None`` si no se puede saber."""
    try:
        if sys.platform == "win32":
            status = _MemoryStatusEx()
            status.dwLength = ctypes.sizeof(_MemoryStatusEx)
            if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                return None
            return int(status.ullAvailPhys // (1024 * 1024))
        meminfo = Path("/proc/meminfo")
        if meminfo.exists():
            for line in meminfo.read_text(encoding="ascii").splitlines():
                if line.startswith("MemAvailable:"):
                    return int(line.split()[1]) // 1024
    except (OSError, ValueError, AttributeError):
        return None
    return None
