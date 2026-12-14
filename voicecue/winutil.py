"""Windows 專用的小工具：把視窗重新置頂（全螢幕放映時保險用）。其他系統什麼都不做。"""
from __future__ import annotations

import sys

HWND_TOPMOST = -1
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOACTIVATE = 0x0010
SWP_SHOWWINDOW = 0x0040
WDA_NONE = 0x0
WDA_EXCLUDEFROMCAPTURE = 0x11


def force_topmost(win_id: int) -> None:
    if sys.platform != "win32" or not win_id:
        return
    try:
        import ctypes
        ctypes.windll.user32.SetWindowPos(ctypes.c_void_p(int(win_id)), ctypes.c_void_p(HWND_TOPMOST),
                                          0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)
    except Exception:
        pass


# 截圖／錄影工具：它們在前景時，我們的視窗不要搶最上層（v0.8.2，否則截圖時小窗會亮在最上面擋住）
CAPTURE_EXES = {
    "screenclippinghost.exe", "snippingtool.exe", "screensketch.exe",   # Windows 剪取工具（Win+Shift+S）
    "line.exe", "lineapp.exe", "sharex.exe", "snipaste.exe", "greenshot.exe",
    "lightshot.exe", "picpick.exe", "faststone capture.exe", "fscapture.exe",
}
PPT_SHOW_CLASS = "screenclass"     # PowerPoint 放映視窗


def should_yield_top(fg_is_ours: bool, fg_exe: str, fg_class: str, fg_topmost: bool) -> bool:
    """定時重新置頂前先問：前景這個視窗要不要讓它？（純邏輯，方便測試）"""
    if fg_is_ours:
        return False
    if (fg_exe or "").lower() in CAPTURE_EXES:
        return True
    return bool(fg_topmost) and (fg_class or "").lower() != PPT_SHOW_CLASS


def _foreground_info():
    """回傳 (是不是我們自己的視窗, 執行檔名, 視窗類別, 是否永遠在最上層)；拿不到回 None。"""
    try:
        import ctypes
        import os
        from ctypes import wintypes
        u32, k32 = ctypes.windll.user32, ctypes.windll.kernel32
        hwnd = u32.GetForegroundWindow()
        if not hwnd:
            return None
        pid = wintypes.DWORD(0)
        u32.GetWindowThreadProcessId(ctypes.c_void_p(hwnd), ctypes.byref(pid))
        ours = int(pid.value) == os.getpid()
        exe = ""
        h = k32.OpenProcess(0x1000, False, pid.value)        # PROCESS_QUERY_LIMITED_INFORMATION
        if h:
            try:
                buf = ctypes.create_unicode_buffer(520)
                n = wintypes.DWORD(520)
                if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)):
                    exe = buf.value.replace("/", "\\").rsplit("\\", 1)[-1]
            finally:
                k32.CloseHandle(h)
        cls = ctypes.create_unicode_buffer(256)
        u32.GetClassNameW(ctypes.c_void_p(hwnd), cls, 256)
        ex = u32.GetWindowLongW(ctypes.c_void_p(hwnd), -20)    # GWL_EXSTYLE
        return ours, exe, cls.value, bool(ex & 0x8)            # WS_EX_TOPMOST
    except Exception:
        return None


def keep_topmost(win_id: int) -> None:
    """給定時器用的置頂：截圖工具或別的最上層視窗在前景時先讓它，投影片放映時照舊拉上來。"""
    if sys.platform != "win32" or not win_id:
        return
    info = _foreground_info()
    if info is not None and should_yield_top(*info):
        return
    force_topmost(win_id)


def set_exclude_from_capture(win_id: int, exclude: bool) -> bool:
    """讓視窗不被螢幕擷取／線上會議分享畫面拍到（實體投影機仍看得到）。"""
    if sys.platform != "win32" or not win_id:
        return False
    try:
        import ctypes
        return bool(ctypes.windll.user32.SetWindowDisplayAffinity(
            ctypes.c_void_p(int(win_id)), WDA_EXCLUDEFROMCAPTURE if exclude else WDA_NONE))
    except Exception:
        return False


def get_display_affinity(win_id: int):
    """讀回 Windows 目前對這個視窗的擷取設定：0 = 看得到，0x11 = 截圖看不到，0x1 = 截圖變黑；讀不到回 None。"""
    if sys.platform != "win32" or not win_id:
        return None
    try:
        import ctypes
        from ctypes import wintypes
        v = wintypes.DWORD(0)
        ok = ctypes.windll.user32.GetWindowDisplayAffinity(ctypes.c_void_p(int(win_id)), ctypes.byref(v))
        return int(v.value) if ok else None
    except Exception:
        return None
