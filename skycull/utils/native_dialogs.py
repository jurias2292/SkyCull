"""Native OS folder pickers—including Windows IFileOpenDialog multi-folder Explorer picker."""

from __future__ import annotations

import ctypes
from ctypes import POINTER, Structure, byref, c_uint32, c_void_p, c_wchar_p
import logging
from pathlib import Path
import sys

from PySide6.QtWidgets import QFileDialog, QWidget

logger = logging.getLogger("skycull.utils.native_dialogs")

# Windows COM / Shell constants for native IFileOpenDialog multi-folder selection
_CLSCTX_INPROC_SERVER = 0x1
_COINIT_APARTMENTTHREADED = 0x2
_S_OK = 0x00000000
_S_FALSE = 0x00000001
_RPC_E_CHANGED_MODE = 0x80010106
_ERROR_CANCELLED_HR = 0x800704C7

_FOS_PICKFOLDERS = 0x00000020
_FOS_FORCEFILESYSTEM = 0x00000040
_FOS_ALLOWMULTISELECT = 0x00000200
_FOS_PATHMUSTEXIST = 0x00000800
_SIGDN_FILESYSPATH = 0x80058000


class _GUID(Structure):
    _fields_ = [
        ("Data1", ctypes.c_uint32),
        ("Data2", ctypes.c_uint16),
        ("Data3", ctypes.c_uint16),
        ("Data4", ctypes.c_ubyte * 8),
    ]

    @classmethod
    def from_string(cls, guid_str: str) -> _GUID:
        cleaned = guid_str.strip("{}")
        parts = cleaned.split("-")
        d1 = int(parts[0], 16)
        d2 = int(parts[1], 16)
        d3 = int(parts[2], 16)
        tail = bytes.fromhex(parts[3] + parts[4])
        return cls(d1, d2, d3, (ctypes.c_ubyte * 8)(*tail))


_CLSID_FILE_OPEN_DIALOG = _GUID.from_string("DC1C5A9C-E88A-4DDE-A5A1-60F82A20AEF7")
_IID_FILE_OPEN_DIALOG = _GUID.from_string("D57C7288-D4AD-4768-BE02-9D969532D960")
_IID_SHELL_ITEM = _GUID.from_string("43826D1E-E718-42EE-BC55-A1E261C37BFE")


def _vtable_call(com_ptr: c_void_p, slot: int, restype, argtypes, *args):
    """Invoke a COM interface method by vtable slot index."""
    vtable_ptr = ctypes.cast(com_ptr, POINTER(POINTER(c_void_p))).contents
    func_type = ctypes.WINFUNCTYPE(restype, c_void_p, *argtypes)
    func = func_type(vtable_ptr[slot])
    return func(com_ptr, *args)


def _com_release(com_ptr: c_void_p | None) -> None:
    if com_ptr and com_ptr.value:
        try:
            _vtable_call(com_ptr, 2, ctypes.c_ulong, [])
        except Exception:
            pass


def _create_windows_file_open_dialog(
    title: str,
    start_dir: str = "",
) -> tuple[c_void_p, bool]:
    """Create and configure a native Windows ``IFileOpenDialog`` for multi-folder picking.

    Returns ``(dialog_ptr, should_co_uninit)``. Caller is responsible for releasing
    ``dialog_ptr`` and calling ``CoUninitialize`` when ``should_co_uninit`` is True.
    """
    ole32 = ctypes.windll.ole32
    shell32 = ctypes.windll.shell32

    hr_init = ole32.CoInitializeEx(None, _COINIT_APARTMENTTHREADED) & 0xFFFFFFFF
    should_uninit = hr_init in (_S_OK, _S_FALSE)
    if hr_init not in (_S_OK, _S_FALSE, _RPC_E_CHANGED_MODE):
        raise OSError(f"CoInitializeEx failed: 0x{hr_init:08X}")

    dialog = c_void_p()
    hr = (
        ole32.CoCreateInstance(
            byref(_CLSID_FILE_OPEN_DIALOG),
            None,
            _CLSCTX_INPROC_SERVER,
            byref(_IID_FILE_OPEN_DIALOG),
            byref(dialog),
        )
        & 0xFFFFFFFF
    )
    if hr != _S_OK or not dialog.value:
        if should_uninit:
            ole32.CoUninitialize()
        raise OSError(f"CoCreateInstance(FileOpenDialog) failed: 0x{hr:08X}")

    try:
        # Slot 10: GetOptions, Slot 9: SetOptions
        opts = c_uint32(0)
        _vtable_call(dialog, 10, ctypes.c_long, [POINTER(c_uint32)], byref(opts))
        new_opts = opts.value | _FOS_PICKFOLDERS | _FOS_ALLOWMULTISELECT | _FOS_FORCEFILESYSTEM | _FOS_PATHMUSTEXIST
        hr_opt = _vtable_call(dialog, 9, ctypes.c_long, [c_uint32], c_uint32(new_opts)) & 0xFFFFFFFF
        if hr_opt != _S_OK:
            raise OSError(f"SetOptions failed: 0x{hr_opt:08X}")

        # Slot 17: SetTitle
        if title:
            _vtable_call(dialog, 17, ctypes.c_long, [c_wchar_p], title)

        # Slot 12: SetFolder (optional starting directory)
        if start_dir:
            p = Path(start_dir)
            if p.is_file():
                p = p.parent
            if p.is_dir():
                folder_item = c_void_p()
                shell32.SHCreateItemFromParsingName.argtypes = [
                    c_wchar_p,
                    c_void_p,
                    POINTER(_GUID),
                    POINTER(c_void_p),
                ]
                shell32.SHCreateItemFromParsingName.restype = ctypes.c_long
                hr_dir = (
                    shell32.SHCreateItemFromParsingName(
                        str(p.resolve()),
                        None,
                        byref(_IID_SHELL_ITEM),
                        byref(folder_item),
                    )
                    & 0xFFFFFFFF
                )
                if hr_dir == _S_OK and folder_item.value:
                    try:
                        _vtable_call(dialog, 12, ctypes.c_long, [c_void_p], folder_item)
                    finally:
                        _com_release(folder_item)
    except Exception:
        _com_release(dialog)
        if should_uninit:
            ole32.CoUninitialize()
        raise

    return dialog, should_uninit


def _windows_pick_multiple_folders(
    parent: QWidget | None,
    title: str,
    start_dir: str = "",
) -> list[str]:
    """Open the native Windows Explorer dialog with multi-folder selection enabled."""
    ole32 = ctypes.windll.ole32
    ole32.CoTaskMemFree.argtypes = [c_void_p]
    ole32.CoTaskMemFree.restype = None

    dialog, should_uninit = _create_windows_file_open_dialog(title=title, start_dir=start_dir)
    hwnd = c_void_p(int(parent.winId())) if (parent is not None and parent.winId()) else c_void_p(0)
    results_array = c_void_p()
    selected: list[str] = []
    try:
        # Slot 3: IModalWindow::Show(hwndOwner)
        hr_show = _vtable_call(dialog, 3, ctypes.c_long, [c_void_p], hwnd) & 0xFFFFFFFF
        if hr_show == _ERROR_CANCELLED_HR:
            return []
        if hr_show != _S_OK:
            raise OSError(f"IFileOpenDialog::Show failed: 0x{hr_show:08X}")

        # Slot 27: IFileOpenDialog::GetResults(IShellItemArray**)
        hr_res = _vtable_call(dialog, 27, ctypes.c_long, [POINTER(c_void_p)], byref(results_array)) & 0xFFFFFFFF
        if hr_res != _S_OK or not results_array.value:
            return []

        # Slot 7: IShellItemArray::GetCount(DWORD*)
        count = c_uint32(0)
        _vtable_call(results_array, 7, ctypes.c_long, [POINTER(c_uint32)], byref(count))

        for idx in range(int(count.value)):
            item = c_void_p()
            # Slot 8: IShellItemArray::GetItemAt(DWORD, IShellItem**)
            hr_item = (
                _vtable_call(
                    results_array,
                    8,
                    ctypes.c_long,
                    [c_uint32, POINTER(c_void_p)],
                    c_uint32(idx),
                    byref(item),
                )
                & 0xFFFFFFFF
            )
            if hr_item != _S_OK or not item.value:
                continue
            try:
                name_ptr = c_void_p()
                # Slot 5: IShellItem::GetDisplayName(SIGDN, LPWSTR*)
                hr_name = (
                    _vtable_call(
                        item,
                        5,
                        ctypes.c_long,
                        [c_uint32, POINTER(c_void_p)],
                        c_uint32(_SIGDN_FILESYSPATH),
                        byref(name_ptr),
                    )
                    & 0xFFFFFFFF
                )
                if hr_name == _S_OK and name_ptr.value:
                    try:
                        path_str = ctypes.wstring_at(name_ptr.value)
                        if path_str:
                            selected.append(path_str)
                    finally:
                        ole32.CoTaskMemFree(name_ptr)
            finally:
                _com_release(item)
    finally:
        _com_release(results_array)
        _com_release(dialog)
        if should_uninit:
            ole32.CoUninitialize()

    return selected


def pick_folders_native(
    parent: QWidget | None,
    title: str,
    start_dir: str = "",
) -> list[str]:
    """Open the native OS Explorer folder picker (supporting multi-folder selection on Windows).

    Always uses the real native OS Explorer dialog—never ``DontUseNativeDialog``.
    On Windows, uses ``IFileOpenDialog`` with ``FOS_PICKFOLDERS | FOS_ALLOWMULTISELECT``
    so multiple folders can be selected via Ctrl/Shift-click, gracefully falling back
    to native ``QFileDialog.getExistingDirectory`` if COM is unavailable.
    """
    if sys.platform == "win32":
        try:
            return _windows_pick_multiple_folders(parent, title=title, start_dir=start_dir)
        except Exception as exc:
            logger.warning("Native Windows multi-folder dialog failed, falling back to single-folder: %s", exc)

    folder = QFileDialog.getExistingDirectory(parent, title, start_dir or ".")
    return [folder] if folder else []
