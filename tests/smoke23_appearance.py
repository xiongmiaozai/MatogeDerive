# -*- coding: utf-8 -*-
"""外观能力回归：12 套预设强调色、自定义色、背景图、遮罩。

跑之前会记下用户真实偏好，结束后原样还原（theme / accent / backdrop /
opacity / bg_image / bg_dim 六项）。

    python tests/smoke23_appearance.py
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QColor, QPainter, QPixmap  # noqa: E402
from PySide6.QtWidgets import QApplication, QFileDialog  # noqa: E402

import derive_app  # noqa: E402
import ui.theme as uitheme  # noqa: E402
import ui.backdrop as backdrop  # noqa: E402

PASS = 0
FAIL = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"PASS {name}")
    else:
        FAIL += 1
        print(f"FAIL {name} {detail}")


def make_image(path: Path) -> None:
    """造一张四角不同色的图，便于肉眼确认 cover 铺满。"""
    pix = QPixmap(800, 600)
    pix.fill(QColor("#1b3a5c"))
    painter = QPainter(pix)
    painter.fillRect(0, 0, 400, 300, QColor("#c2326f"))
    painter.fillRect(400, 300, 400, 300, QColor("#0c8484"))
    painter.end()
    pix.save(str(path))


app = QApplication.instance() or QApplication(sys.argv)
win = derive_app.MainWindow()
win.resize(1100, 700)
win.show()
app.processEvents()

# ---------------------------------------------------------------- 记录原状
s = win.settings
before = {
    "theme": win._theme_pref,
    "accent": win._accent,
    "backdrop": win._backdrop,
    "opacity": win._opacity,
    "bg_image": win._bg_image,
    "bg_dim": win._bg_dim,
}

tmp = Path(tempfile.mkdtemp(prefix="bgtest_"))
img = tmp / "bg.png"
make_image(img)

# ---------------------------------------------------------------- 强调色
check("预设数量 >= 12", len(uitheme.ACCENT_ORDER) >= 12, str(len(uitheme.ACCENT_ORDER)))
ok_all = True
for key in uitheme.ACCENT_ORDER:
    win.set_accent(key)
    base = uitheme.ACCENT_BASE = uitheme.accent_base(win._theme, key)
    if base.lower() not in win.styleSheet().lower():
        ok_all = False
        print("   缺色:", key, base)
check("12 套预设都能落到样式表", ok_all)

win.set_accent("#12ab34")
check("自定义 #rrggbb 生效", "#12ab34" in win.styleSheet().lower())
check("自定义色被接受为合法值", win._accent == "#12ab34")

win.set_accent("不是颜色")
check("非法强调色回退成 blue", win._accent == "blue")

# ---------------------------------------------------------------- 背景图
# 用户可能自己在用背景图（真实数据），先清空再验「没有背景图」这个状态
win.set_bg_image("")
check("清空后没有背景图", not win._has_bg())
win.set_bg_image(str(img))
check("设图后 _has_bg", win._has_bg())
sheet = win.styleSheet()
check("样式表让内容区透明", "#bodyCanvas { background: transparent; }" in sheet)
check("图片被读成 pixmap", win._bg_pix is not None and not win._bg_pix.isNull())
app.processEvents()
scaled = win._scaled_bg()
check("按窗口尺寸 cover 缩放", scaled is not None
      and scaled.width() >= win.width() and scaled.height() >= win.height(),
      f"{scaled.width() if scaled else 0}x{scaled.height() if scaled else 0} vs {win.width()}x{win.height()}")

win.set_bg_dim(70)
check("遮罩记进设置", int(s.value("ui/bg_dim", 0)) == 70)
win.set_bg_dim(999)
check("遮罩越界夹到 90", win._bg_dim == 90)

win.set_bg_image("")
check("清图后不再画背景", not win._has_bg())
check("清图后样式表不再透明", "#bodyCanvas { background: transparent; }" not in win.styleSheet())

bad = tmp / "nope.png"
win.set_bg_image(str(bad))
check("路径不存在不崩且按无背景处理", not win._has_bg() and win._bg_image == str(bad))
win.set_bg_image("")

# ---------------------------------------------------------------- 设置面板
dlg = derive_app.SettingsDialog(win, win.app_settings)
check("外观页排第一", dlg.tabs.tabText(0) == "外观")
check("有背景图选择按钮", getattr(dlg, "btn_bg_pick", None) is not None)
check("有背景图清除按钮", getattr(dlg, "btn_bg_clear", None) is not None)
check("有压暗滑块", getattr(dlg, "slider_bg_dim", None) is not None
      and dlg.slider_bg_dim.minimum() == 0)
check("有 12 颗色点", len(dlg.accent_buttons) == len(uitheme.ACCENT_ORDER))
check("有自定义色按钮", getattr(dlg, "btn_custom_accent", None) is not None)

# 走一遍真实的「选了图」路径：替换掉文件对话框，避免弹窗卡住
orig = QFileDialog.getOpenFileName
QFileDialog.getOpenFileName = staticmethod(lambda *a, **k: (str(img), ""))
try:
    dlg._pick_bg_image()
finally:
    QFileDialog.getOpenFileName = orig
check("界面选图后立刻生效", win._has_bg())
check("界面选图后说明文字带文件名", "bg.png" in dlg.lbl_bg_image.text())
dlg._clear_bg_image()
check("界面清除后回到无背景", not win._has_bg())

# 自定义色按钮：替换取色器返回固定色
orig_color = __import__("PySide6.QtWidgets", fromlist=["QColorDialog"]).QColorDialog.getColor
import PySide6.QtWidgets as QtW  # noqa: E402
QtW.QColorDialog.getColor = staticmethod(lambda *a, **k: QColor("#7a1fa2"))
try:
    dlg._pick_custom_accent()
finally:
    QtW.QColorDialog.getColor = orig_color
check("取色器选的颜色落到样式表", "#7a1fa2" in win.styleSheet().lower())
check("自定义色点被点亮", dlg.btn_custom_accent.text() == "自定义")

dlg.close()

# ---------------------------------------------------------------- 还原
win.set_theme(str(before["theme"]))
win.set_accent(str(before["accent"]))
win.set_backdrop(str(before["backdrop"]), int(before["opacity"]))
win.set_bg_image(str(before["bg_image"]))
win.set_bg_dim(int(before["bg_dim"]))
restored = {
    "theme": win._theme_pref,
    "accent": win._accent,
    "backdrop": win._backdrop,
    "opacity": win._opacity,
    "bg_image": win._bg_image,
    "bg_dim": win._bg_dim,
}
check("偏好已还原", restored == before, f"{restored} != {before}")

win.close()
print(f"\n{PASS}/{PASS + FAIL} passed")
sys.exit(0 if FAIL == 0 else 1)
