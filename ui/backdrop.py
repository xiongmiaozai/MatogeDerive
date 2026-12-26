# -*- coding: utf-8 -*-
"""窗口背景效果：实色 / 半透明 / 系统磨砂（Windows 11 Mica·Acrylic）。

三档语义：
- `solid`       纯实色，什么都不做（默认）
- `translucent` 整窗不透明度（70–100%），Windows / macOS 都能用
- `mica`        Windows 11 的系统材质（DWM backdrop），mac 与旧系统自动退回 `translucent`

调用点只有两个：主窗第一次显示之后、以及设置里改了这一项之后。
Qt 的窗口要在真正建出原生句柄（show 之后）才有 winId，所以别在 __init__ 里调。
"""
from __future__ import annotations

import sys

MODE_SOLID = "solid"
MODE_TRANSLUCENT = "translucent"
MODE_MICA = "mica"
MODES = (MODE_SOLID, MODE_TRANSLUCENT, MODE_MICA)
LABELS = {MODE_SOLID: "实色", MODE_TRANSLUCENT: "半透明（整窗）",
          MODE_MICA: "系统磨砂（实验 · 仅标题栏）"}

# DWM 属性号：38 = DWMWA_SYSTEMBACKDROP_TYPE（Win11 22H2+）
_DWMWA_SYSTEMBACKDROP_TYPE = 38
# 34 = DWMWA_EXTEND_FRAME_INTO_CLIENT_AREA：让系统材质铺满客户区，而不只是标题栏
_DWMWA_EXTEND_FRAME = 34
_BACKDROP_NONE = 1
_BACKDROP_MICA = 2
_BACKDROP_ACRYLIC = 3


def available_modes() -> tuple[str, ...]:
    """当前平台真正能用的模式（mac / 旧 Windows 不列磨砂）。"""
    if sys.platform.startswith("win"):
        return MODES
    return (MODE_SOLID, MODE_TRANSLUCENT)


def _set_dwm(hwnd: int, value: int, attribute: int = _DWMWA_SYSTEMBACKDROP_TYPE) -> bool:
    import ctypes

    try:
        dwm = ctypes.windll.dwmapi
    except (AttributeError, OSError):
        return False
    arg = ctypes.c_int(value)
    try:
        ret = dwm.DwmSetWindowAttribute(hwnd, attribute,
                                       ctypes.byref(arg), ctypes.sizeof(arg))
    except OSError:
        return False
    return ret == 0


def apply(window, mode: str, opacity: int = 92) -> str:
    """按 mode 给 window 上效果，返回**实际生效**的模式（可能降级）。

    opacity 只在半透明档生效，范围 70–100。
    """
    mode = mode if mode in MODES else MODE_SOLID
    opacity = max(70, min(100, int(opacity or 92)))

    # 先复位，避免从 mica 切到别的档时留着半透明窗口
    try:
        window.setWindowOpacity(1.0)
    except Exception:  # noqa: BLE001
        pass
    _clear_translucent(window)

    if mode == MODE_SOLID:
        if sys.platform.startswith("win") and window.isVisible():
            hwnd = int(window.winId())
            _set_dwm(hwnd, _BACKDROP_NONE)
            _set_dwm(hwnd, 0, _DWMWA_EXTEND_FRAME)
        return MODE_SOLID

    if mode == MODE_MICA:
        if sys.platform.startswith("win") and window.isVisible():
            hwnd = int(window.winId())
            # 先让材质铺到客户区，再选 Mica、退而求其次 Acrylic
            _set_dwm(hwnd, 1, _DWMWA_EXTEND_FRAME)
            if _set_dwm(hwnd, _BACKDROP_MICA) or _set_dwm(hwnd, _BACKDROP_ACRYLIC):
                _set_translucent(window)
                return MODE_MICA
        # 老系统 / 非 Windows：降级成整体半透明，至少别什么都不发生
        mode = MODE_TRANSLUCENT

    try:
        window.setWindowOpacity(opacity / 100.0)
    except Exception:  # noqa: BLE001
        return MODE_SOLID
    return mode


def _set_translucent(window) -> None:
    """让窗口不铺自己的底色，DWM 材质才透得出来。"""
    try:
        from PySide6.QtCore import Qt

        window.setAttribute(Qt.WA_TranslucentBackground, True)
        window.update()
    except Exception:  # noqa: BLE001
        pass


def _clear_translucent(window) -> None:
    try:
        from PySide6.QtCore import Qt

        window.setAttribute(Qt.WA_TranslucentBackground, False)
        window.update()
    except Exception:  # noqa: BLE001
        pass
