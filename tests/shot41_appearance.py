# -*- coding: utf-8 -*-
"""外观四件套（配色方案 / 圆角 / 字号 / 密度）实拍对比。

四张：默认冷灰标准、暖米+大圆角+大字号+宽松、中性灰+小圆角+小字号+紧凑、
深色暖米、以及设置对话框外观页。真实平台截图（offscreen 中文全方框）。
跑完把设置恢复默认，不留副作用。
"""
import os
import sys
import time

TOOL = r"D:\mc\光影开发\05_工具\多分辨率转化"
sys.path.insert(0, TOOL)
os.chdir(TOOL)
os.environ.pop("QT_QPA_PLATFORM", None)

from PySide6.QtWidgets import QApplication  # noqa: E402

app = QApplication(sys.argv)

import derive_app as da  # noqa: E402

win = da.MainWindow()
win.resize(1440, 900)
win.show()


def settle(n=30):
    for _ in range(n):
        app.processEvents()
        time.sleep(0.03)


settle(40)


def shot(name, hub=True):
    """截一张；hub=True 时先退回项目页（改外观不应该换页，这里只是保险）。"""
    if hub:
        win.stack.setCurrentIndex(0)
        win._sync_header()
        settle(16)
    p = os.path.join(TOOL, "tests", name)
    win.grab().save(p)
    print(f"saved {name}  stack={win.stack.currentIndex()}")
    return p


win.show_hub()
settle()
if win.hub_list.count():
    win._hub_pick(win.hub_list.item(0))
    win.hub_list.setCurrentRow(0)
    settle()
print("初始 stack:", win.stack.currentIndex())

win.set_scheme("cool")
win.set_radius_scale("normal")
win.set_font_scale("normal")
win.set_density("normal")
print("改档后 stack:", win.stack.currentIndex(), "(应始终为 0)")
shot("look_01_default.png")

win.set_scheme("warm")
win.set_radius_scale("large")
win.set_font_scale("large")
win.set_density("roomy")
print("改档后 stack:", win.stack.currentIndex())
shot("look_02_warm_roomy.png")

win.set_scheme("neutral")
win.set_radius_scale("small")
win.set_font_scale("small")
win.set_density("compact")
print("改档后 stack:", win.stack.currentIndex())
shot("look_03_neutral_compact.png")

win.set_theme("dark")
win.set_scheme("warm")
win.set_radius_scale("normal")
win.set_font_scale("normal")
win.set_density("normal")
shot("look_04_dark_warm.png")

# 设置对话框外观页
win.set_theme("light")
win.set_scheme("warm")
settle(10)
dlg = da.SettingsDialog(win, win.app_settings)
dlg.resize(720, 800)
dlg.show()
settle(35)
p = os.path.join(TOOL, "tests", "look_05_settings.png")
dlg.grab().save(p)
print("saved look_05_settings.png")
print("scheme combo:", dlg.combo_scheme.currentData(), "项数", dlg.combo_scheme.count())
print("radius buttons:", sorted(dlg.radius_buttons))
print("font buttons:", sorted(dlg.font_buttons))
print("density buttons:", sorted(dlg.density_buttons))
dlg.close()

# 恢复默认，别把测试档位留在用户的真实设置里
win.set_scheme("cool")
win.set_radius_scale("normal")
win.set_font_scale("normal")
win.set_density("normal")
win.set_theme("auto")
settle(8)
print("已恢复:", win._scheme, win._radius_scale, win._font_scale, win._density, win._theme_pref)
win.close()
