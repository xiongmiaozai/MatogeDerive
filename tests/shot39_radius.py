# -*- coding: utf-8 -*-
"""圆角令牌落地前后对比：同一窗口、同一页面，先用旧 QSS 抓一张，再换新 QSS 抓一张。

旧 QSS 从 theme.py.bak_radius 里载入，不是回忆出来的。
真实平台（offscreen 下中文全方框）。
"""
import importlib.util
import os
import sys
import time
from collections import Counter
import re

TOOL = r"D:\mc\光影开发\05_工具\多分辨率转化"
sys.path.insert(0, TOOL)
os.chdir(TOOL)
os.environ.pop("QT_QPA_PLATFORM", None)

from PySide6.QtWidgets import QApplication  # noqa: E402

app = QApplication(sys.argv)

import ui.theme as theme  # noqa: E402
import derive_app as da  # noqa: E402


def load_old():
    # 备份文件后缀不是 .py，spec_from_file_location 会拿不到 loader，必须显式给 SourceFileLoader
    from importlib.machinery import SourceFileLoader

    loader = SourceFileLoader("theme_old", os.path.join(TOOL, "theme.py.bak_radius"))
    spec = importlib.util.spec_from_loader("theme_old", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


old = load_old()
old_qss = old.qss("light")
new_qss = theme.qss("light")


def radius_hist(css):
    vals = re.findall(r"border-radius: *([0-9]+)px", css)
    return Counter(int(v) for v in vals)


print("旧圆角分布:", dict(sorted(radius_hist(old_qss).items())))
print("新圆角分布:", dict(sorted(radius_hist(new_qss).items())))

win = da.MainWindow()
win.resize(1440, 900)
win.show()
for _ in range(40):
    app.processEvents()
    time.sleep(0.03)


def settle(n=25):
    for _ in range(n):
        app.processEvents()
        time.sleep(0.03)


def shot(css, name):
    win.setStyleSheet(css)
    settle()
    path = os.path.join(TOOL, "tests", name)
    win.grab().save(path)
    print("saved", path)


# ---- 项目页
shot(old_qss, "radius_before_hub.png")
shot(new_qss, "radius_after_hub.png")

# ---- 尺寸转化页
project = None
for p in win.store.projects:
    if "南柯" in str(p.get("name")):
        project = p
        break
project = project or (win.store.projects[0] if win.store.projects else None)
if project is not None:
    win.open_project(project)
    settle()
    win.nav_derive.click()
    settle()
    shot(old_qss, "radius_before_derive.png")
    shot(new_qss, "radius_after_derive.png")

print("done")
win.close()
