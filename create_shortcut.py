"""Create a desktop shortcut for the usage monitor widget (cross-platform).

- Windows: creates a .lnk shortcut via pywin32 COM, with a lightning-bolt icon.
- macOS: creates a .command shell script on the Desktop with execute permission.

On Windows the shortcut targets a *branded* copy of pythonw.exe
(UseEveryTokenWisely.exe) whose version info names this widget, so Task
Manager shows "Use Every Token Wisely" instead of yet another "Python".
"""

import os
import shutil
import struct
import sys
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent
PYTHON_EXE = sys.executable
MAIN_PY = PROJECT_DIR / "main.py"


# --------------------------------------------------------------------------
# Windows: branded interpreter copy
# --------------------------------------------------------------------------
def _branded_pythonw() -> Path:
    """Return pythonw.exe, renamed + re-described as the widget.

    Task Manager labels a process by the exe's FileDescription, so a bare
    pythonw.exe shows up as just "Python" — indistinguishable from every
    other Python process. A copy of pythonw.exe under our own name, with a
    rewritten version resource, shows up as the widget instead. The copy
    lives in the project dir (no admin rights needed there; it finds the
    Python DLL + stdlib via PATH, like pythonw itself). Falls back to the
    plain pythonw.exe if anything goes wrong.
    """
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    if not pythonw.exists():
        return pythonw
    branded = PROJECT_DIR / "UseEveryTokenWisely.exe"
    try:
        if not branded.exists() or branded.stat().st_size != pythonw.stat().st_size:
            shutil.copyfile(pythonw, branded)
        _rewrite_version_info(branded)
    except Exception as exc:  # noqa: BLE001 — branding is best-effort
        print(f"Branding skipped ({exc}); using plain pythonw.exe")
        return pythonw
    return branded


def _utf16(s: str) -> bytes:
    return s.encode("utf-16-le") + b"\x00\x00"


def _pad4(buf: bytearray) -> None:
    while len(buf) % 4:
        buf.append(0)


def _block(wtype: int, key: str, children: list, value: bytes) -> bytes:
    """One VS_VERSIONINFO node: header + key + (value) + children, 4-aligned."""
    if wtype == 0:
        value_len = len(value)
    else:
        value_len = len(value) // 2
    head = bytearray(struct.pack("<HHH", 0, value_len, wtype))
    head += _utf16(key)
    _pad4(head)
    head += value
    _pad4(head)
    for child in children:
        head += child
    return struct.pack("<H", len(head)) + head[2:]


def _string_block(key: str, value: str) -> bytes:
    return _block(1, key, [], _utf16(value))


def _build_version_resource(strings: dict, ver: tuple) -> bytes:
    fixed = struct.pack(
        "<13I",
        0xFEEF04BD,  # signature
        0x00010000,  # struct version 1.0
        (ver[0] << 16) | ver[1], (ver[2] << 16) | ver[3],  # file version
        (ver[0] << 16) | ver[1], (ver[2] << 16) | ver[3],  # product version
        0x3F, 0, 0x00040004,  # flags mask, flags, OS = Windows NT 32-bit
        1, 0,  # type = APP, subtype
        0, 0,  # file date
    )
    table = _block(
        1, "040904b0", [_string_block(k, v) for k, v in strings.items()], b""
    )
    sfi = _block(1, "StringFileInfo", [table], b"")
    var = _block(0, "Translation", [], struct.pack("<I", 0x04B00409))
    vfi = _block(1, "VarFileInfo", [var], b"")
    return _block(0, "VS_VERSION_INFO", [sfi, vfi], fixed)


def _rewrite_version_info(exe: Path) -> None:
    """Replace the exe's RT_VERSION resource with our own strings."""
    import win32api

    ver = sys.version_info
    ver_str = f"{ver.major}.{ver.minor}.{ver.micro}.0"
    data = _build_version_resource(
        {
            "CompanyName": "dunsberg",
            "FileDescription": "Use Every Token Wisely",
            "FileVersion": ver_str,
            "InternalName": "UseEveryTokenWisely",
            "LegalCopyright": "MIT License",
            "OriginalFilename": exe.name,
            "ProductName": "Use Every Token Wisely",
            "ProductVersion": ver_str,
        },
        (ver.major, ver.minor, ver.micro, 0),
    )
    handle = win32api.BeginUpdateResource(str(exe), False)
    try:
        win32api.UpdateResource(handle, 16, 1, 0x0409, data)
    except TypeError:
        # Other pywin32 builds take (handle, type, name, data, language).
        win32api.UpdateResource(handle, 16, 1, data, 0x0409)
    win32api.EndUpdateResource(handle, False)


if sys.platform == "win32":
    PYTHON_EXE = str(_branded_pythonw())


def main():
    if sys.platform == "darwin":
        _create_mac_shortcut()
    else:
        _create_windows_shortcut()


# --------------------------------------------------------------------------
# macOS
# --------------------------------------------------------------------------
def _create_mac_shortcut():
    shortcut_path = Path.home() / "Desktop" / "Use Every Token Wisely.command"
    script = f"""#!/bin/bash
cd "{PROJECT_DIR}"
"{PYTHON_EXE}" "{MAIN_PY}"
"""
    shortcut_path.write_text(script, encoding="utf-8")
    os.chmod(shortcut_path, 0o755)  # make executable
    print(f"Shortcut created: {shortcut_path}")
    print("Double-click the .command file to launch.")
    print("(You may need to right-click → Open the first time to bypass Gatekeeper.)")


# --------------------------------------------------------------------------
# Windows
# --------------------------------------------------------------------------
def _create_windows_shortcut():
    import pythoncom
    from win32com.shell import shell

    shortcut_path = Path.home() / "Desktop" / "Use Every Token Wisely.lnk"
    icon_path = PROJECT_DIR / "icon.ico"

    if not icon_path.exists():
        _create_icon_windows(icon_path)

    pythoncom.CoInitialize()
    shell_link = pythoncom.CoCreateInstance(
        shell.CLSID_ShellLink,
        None,
        pythoncom.CLSCTX_INPROC_SERVER,
        shell.IID_IShellLink,
    )
    shell_link.SetPath(str(PYTHON_EXE))
    shell_link.SetArguments(f'"{MAIN_PY}"')
    shell_link.SetWorkingDirectory(str(PROJECT_DIR))
    shell_link.SetDescription("AI usage monitor for Claude, ChatGPT, ZCode, Kimi, Antigravity")
    if icon_path.exists():
        shell_link.SetIconLocation(str(icon_path), 0)

    persist_file = shell_link.QueryInterface(pythoncom.IID_IPersistFile)
    persist_file.Save(str(shortcut_path), 0)

    print(f"Shortcut created: {shortcut_path}")
    print("Double-click the desktop icon to launch.")


def _create_icon_windows(icon_path: Path):
    """Generate a simple lightning-bolt icon (Windows only, needs Pillow)."""
    try:
        from PIL import Image, ImageDraw

        img = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)
        points = [(140, 20), (90, 140), (120, 140), (100, 236),
                  (180, 100), (140, 100)]
        draw.polygon(points, fill=(255, 204, 0, 255))
        img.save(str(icon_path), format="ICO",
                 sizes=[(256, 256), (48, 48), (32, 32), (16, 16)])
        print(f"Icon created: {icon_path}")
    except ImportError:
        print("Pillow not installed, using default icon")


if __name__ == "__main__":
    main()
