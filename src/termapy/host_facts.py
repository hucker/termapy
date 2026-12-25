"""What termapy reads of the machine it runs on: its OS, CPU, GPUs, displays, power and memory.

``/log.fingerprint`` and ``/app.speedtest`` show these facts, both behind
the ``host_info`` capability, to compare a slow session with a fast one.
The OS is read everywhere (``read_os``, the one home of the ``platform``
module here); the rest is Windows only, from the standard library
(``winreg`` and ``ctypes``), because the slow machine was a Windows
laptop, and on another OS each of those readers answers None.  Nothing
here names the person or the machine: a program's GPU preference names it
by file name, never by path, and only for the terminals termapy draws in.

The codes are Microsoft's: the power modes are the overlay schemes on its
page "Customize the Windows performance power slider", and a GPU
preference is the value Windows Settings > Graphics writes under
``UserGpuPreferences`` (0 lets Windows decide, 1 saves power, 2 is the
high-performance GPU).
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import PureWindowsPath

# Windows' display adapter class: one numbered subkey per installed driver.
_DISPLAY_CLASS = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
_CPU_KEY = r"HARDWARE\DESCRIPTION\System\CentralProcessor\0"
_GPU_PREFERENCES_KEY = r"Software\Microsoft\DirectX\UserGpuPreferences"
_SCALE_KEY = r"Control Panel\Desktop\WindowMetrics"

# Settings > System > Power & battery > Power mode, by the overlay scheme
# Windows reports.  The all-zeros scheme is no overlay: the default.
POWER_MODES: dict[str, str] = {
    "961cc777-2547-4f9d-8174-7d86181b8a7a": "Best power efficiency",
    "00000000-0000-0000-0000-000000000000": "Balanced",
    "3af9b8d9-7c97-431d-ad78-34a8bfea439f": "Better performance",
    "ded574b5-45a0-4f42-8737-46345c09c238": "Best performance",
}

# Settings > System > Display > Graphics, by a program's GpuPreference.
GPU_PREFERENCES: dict[str, str] = {
    "0": "Let Windows decide",
    "1": "Power saving",
    "2": "High performance",
}

# The programs whose GPU preference the fingerprint reports: the terminals
# termapy draws in.  Any other says nothing about termapy, and the list
# would show what else the person runs.
TERMINAL_PROGRAMS = ("code.exe", "code - insiders.exe", "windowsterminal.exe")


@dataclass(frozen=True)
class OsFacts:
    """The OS by its parts, never the machine's name.

    Attributes:
        platform: Python's one-line platform (``Windows-11-10.0.26300-SP0``).
        system: The OS's name (``Windows``, ``Linux``, ``Darwin``).
        release: Its release (``11``, a Linux kernel's version).
        machine: The CPU's architecture (``AMD64``, ``arm64``).
        processor: The CPU as the OS names it, None where it names none.
        summary: The OS in a few words, for one line of a report
            (``Windows 11 (10.0.26300)``, ``macOS 15.1``, ``Linux 6.6.87``).
    """

    platform: str
    system: str
    release: str
    machine: str
    processor: str | None
    summary: str


@dataclass(frozen=True)
class Gpu:
    """One installed display driver: the adapter's name, the driver's version and date (ISO)."""

    name: str
    driver_version: str | None
    driver_date: str | None


@dataclass(frozen=True)
class Display:
    """One display on the desktop, in its current mode."""

    width: int
    height: int
    refresh_hz: int
    main: bool


@dataclass(frozen=True)
class Power:
    """Where the power comes from, and the mode Windows runs in."""

    plugged_in: bool | None
    battery_percent: int | None
    battery_saver: bool
    mode: str | None


def iso_date(text: str | None) -> str | None:
    """A driver date as Windows writes it, ``9-16-2025``, as ``2025-09-16``; None when it is not one."""
    parts = (text or "").split("-")
    if len(parts) != 3 or not all(part.isdigit() for part in parts):
        return None
    month, day, year = (int(part) for part in parts)
    return f"{year:04d}-{month:02d}-{day:02d}"


def gpu_preference(value: str) -> str | None:
    """The Settings name of a ``UserGpuPreferences`` value's GPU preference; None when it sets none.

    A value holds ``name=value;`` pairs: ``SwapEffectUpgradeEnable=1;GpuPreference=2;``.
    A code Microsoft does not name shows as itself.
    """
    for pair in value.split(";"):
        name, _, code = pair.partition("=")
        if name.strip() == "GpuPreference":
            return GPU_PREFERENCES.get(code.strip(), code.strip())
    return None


def power_mode(scheme: str) -> str:
    """The Settings name of a power overlay scheme; a scheme Microsoft does not name shows as itself."""
    return POWER_MODES.get(scheme.lower(), scheme.lower())


def _registry_value(root: int, path: str, name: str) -> object:
    """One registry value, or None when the key or the value is missing."""
    if sys.platform != "win32":
        return None
    import winreg

    try:
        with winreg.OpenKey(root, path) as key:
            return winreg.QueryValueEx(key, name)[0]
    except OSError:
        return None


def read_os() -> OsFacts:
    """The OS this runs on: its name, release and architecture, on every OS."""
    import platform

    system = platform.system()
    release = platform.release()
    if system == "Windows":
        summary = f"Windows {release} ({platform.version()})"
    elif system == "Darwin":
        summary = f"macOS {platform.mac_ver()[0] or release}"
    else:
        summary = f"{system} {release}"
    return OsFacts(
        platform=platform.platform(),
        system=system,
        release=release,
        machine=platform.machine(),
        processor=platform.processor() or None,
        summary=summary,
    )


def read_cpu_name() -> str | None:
    """The CPU's name as its maker gives it, ``AMD Ryzen 9 7945HX ...``; None off Windows."""
    if sys.platform != "win32":
        return None
    import winreg

    name = _registry_value(winreg.HKEY_LOCAL_MACHINE, _CPU_KEY, "ProcessorNameString")
    if not isinstance(name, str) or not name.strip():
        return None
    return name.strip()


def read_gpus() -> list[Gpu] | None:
    """The installed display drivers, each adapter once, in Windows' order; None off Windows.

    A laptop with two GPUs lists both.  A key without an adapter name is
    left over from a removed driver and is skipped.
    """
    if sys.platform != "win32":
        return None
    import winreg

    found: list[Gpu] = []
    try:
        adapters = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, _DISPLAY_CLASS)
    except OSError:
        return found
    with adapters:
        index = 0
        while True:
            try:
                sub = winreg.EnumKey(adapters, index)
            except OSError:
                break
            index += 1
            if not sub.isdigit():
                continue
            path = f"{_DISPLAY_CLASS}\\{sub}"
            name = _registry_value(winreg.HKEY_LOCAL_MACHINE, path, "DriverDesc")
            if not isinstance(name, str) or not name.strip():
                continue
            version = _registry_value(winreg.HKEY_LOCAL_MACHINE, path, "DriverVersion")
            date = _registry_value(winreg.HKEY_LOCAL_MACHINE, path, "DriverDate")
            found.append(
                Gpu(
                    name.strip(),
                    version if isinstance(version, str) else None,
                    iso_date(date if isinstance(date, str) else None),
                )
            )
    return found


def read_gpu_preferences() -> dict[str, str] | None:
    """Each terminal program's GPU preference, by file name (``Code.exe``); None off Windows."""
    if sys.platform != "win32":
        return None
    import winreg

    found: dict[str, str] = {}
    try:
        preferences = winreg.OpenKey(winreg.HKEY_CURRENT_USER, _GPU_PREFERENCES_KEY)
    except OSError:
        return found
    with preferences:
        index = 0
        while True:
            try:
                program, value, _ = winreg.EnumValue(preferences, index)
            except OSError:
                break
            index += 1
            name = PureWindowsPath(program).name
            setting = gpu_preference(value) if isinstance(value, str) else None
            if name.lower() in TERMINAL_PROGRAMS and setting is not None:
                found[name] = setting
    return found


def read_displays() -> list[Display] | None:
    """The displays on the desktop in their current modes, the main one first; None off Windows."""
    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes

    class DisplayDevice(ctypes.Structure):
        _fields_ = [
            ("cb", wintypes.DWORD),
            ("DeviceName", wintypes.WCHAR * 32),
            ("DeviceString", wintypes.WCHAR * 128),
            ("StateFlags", wintypes.DWORD),
            ("DeviceID", wintypes.WCHAR * 128),
            ("DeviceKey", wintypes.WCHAR * 128),
        ]

    class DevMode(ctypes.Structure):
        _fields_ = [
            ("dmDeviceName", wintypes.WCHAR * 32),
            ("dmSpecVersion", wintypes.WORD),
            ("dmDriverVersion", wintypes.WORD),
            ("dmSize", wintypes.WORD),
            ("dmDriverExtra", wintypes.WORD),
            ("dmFields", wintypes.DWORD),
            ("dmPositionX", wintypes.LONG),
            ("dmPositionY", wintypes.LONG),
            ("dmDisplayOrientation", wintypes.DWORD),
            ("dmDisplayFixedOutput", wintypes.DWORD),
            ("dmColor", ctypes.c_short),
            ("dmDuplex", ctypes.c_short),
            ("dmYResolution", ctypes.c_short),
            ("dmTTOption", ctypes.c_short),
            ("dmCollate", ctypes.c_short),
            ("dmFormName", wintypes.WCHAR * 32),
            ("dmLogPixels", wintypes.WORD),
            ("dmBitsPerPel", wintypes.DWORD),
            ("dmPelsWidth", wintypes.DWORD),
            ("dmPelsHeight", wintypes.DWORD),
            ("dmDisplayFlags", wintypes.DWORD),
            ("dmDisplayFrequency", wintypes.DWORD),
        ]

    attached, primary = 0x1, 0x4  # DISPLAY_DEVICE_ATTACHED_TO_DESKTOP, _PRIMARY_DEVICE
    current = -1  # ENUM_CURRENT_SETTINGS
    user32 = ctypes.WinDLL("user32")
    found: list[Display] = []
    index = 0
    while True:
        device = DisplayDevice()
        device.cb = ctypes.sizeof(device)
        if not user32.EnumDisplayDevicesW(None, index, ctypes.byref(device), 0):
            break
        index += 1
        if not device.StateFlags & attached:
            continue
        mode = DevMode()
        mode.dmSize = ctypes.sizeof(mode)
        if user32.EnumDisplaySettingsW(device.DeviceName, current, ctypes.byref(mode)):
            found.append(
                Display(
                    mode.dmPelsWidth,
                    mode.dmPelsHeight,
                    mode.dmDisplayFrequency,
                    bool(device.StateFlags & primary),
                )
            )
    return sorted(found, key=lambda display: not display.main)


def read_scale_percent() -> int | None:
    """The main display's scale, ``150`` for 150%, from the DPI Windows applied at sign-in; None off Windows."""
    if sys.platform != "win32":
        return None
    import winreg

    dpi = _registry_value(winreg.HKEY_CURRENT_USER, _SCALE_KEY, "AppliedDPI")
    return round(dpi * 100 / 96) if isinstance(dpi, int) and dpi > 0 else None


def read_power() -> Power | None:
    """Plugged in or on battery, the battery's charge and saver, and the power mode; None off Windows."""
    if sys.platform != "win32":
        return None
    import ctypes
    import uuid
    from ctypes import wintypes

    class SystemPowerStatus(ctypes.Structure):
        _fields_ = [
            ("ACLineStatus", ctypes.c_ubyte),
            ("BatteryFlag", ctypes.c_ubyte),
            ("BatteryLifePercent", ctypes.c_ubyte),
            ("SystemStatusFlag", ctypes.c_ubyte),
            ("BatteryLifeTime", wintypes.DWORD),
            ("BatteryFullLifeTime", wintypes.DWORD),
        ]

    no_battery, unknown = 128, 255  # BatteryFlag; 255 is also an unknown percent
    status = SystemPowerStatus()
    if not ctypes.WinDLL("kernel32").GetSystemPowerStatus(ctypes.byref(status)):
        return None
    has_battery = status.BatteryFlag != unknown and not status.BatteryFlag & no_battery
    percent = status.BatteryLifePercent
    mode: str | None = None
    scheme = (ctypes.c_ubyte * 16)()
    try:
        if ctypes.WinDLL("powrprof").PowerGetEffectiveOverlayScheme(ctypes.byref(scheme)) == 0:
            mode = power_mode(str(uuid.UUID(bytes_le=bytes(scheme))))
    except (AttributeError, OSError):
        mode = None  # a Windows older than the power slider
    return Power(
        plugged_in={0: False, 1: True}.get(status.ACLineStatus),
        battery_percent=percent if has_battery and percent != unknown else None,
        battery_saver=status.SystemStatusFlag == 1,
        mode=mode,
    )


def read_memory() -> tuple[int, int] | None:
    """The machine's memory and how much of it is free, in bytes; None off Windows."""
    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes

    class MemoryStatus(ctypes.Structure):
        _fields_ = [
            ("dwLength", wintypes.DWORD),
            ("dwMemoryLoad", wintypes.DWORD),
            ("ullTotalPhys", ctypes.c_ulonglong),
            ("ullAvailPhys", ctypes.c_ulonglong),
            ("ullTotalPageFile", ctypes.c_ulonglong),
            ("ullAvailPageFile", ctypes.c_ulonglong),
            ("ullTotalVirtual", ctypes.c_ulonglong),
            ("ullAvailVirtual", ctypes.c_ulonglong),
            ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
        ]

    status = MemoryStatus()
    status.dwLength = ctypes.sizeof(status)
    if not ctypes.WinDLL("kernel32").GlobalMemoryStatusEx(ctypes.byref(status)):
        return None
    return status.ullTotalPhys, status.ullAvailPhys
