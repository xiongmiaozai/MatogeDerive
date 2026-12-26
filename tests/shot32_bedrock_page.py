# -*- coding: utf-8 -*-
"""给「基岩转换」页抓两张真实平台截图（offscreen 下中文全是方框，必须真实平台）。"""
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
for _ in range(40):
    app.processEvents()
    time.sleep(0.03)

# 用真实项目：优先「南柯一梦」，否则第一个
project = None
for p in win.store.projects:
    if "南柯" in str(p.get("name")):
        project = p
        break
project = project or (win.store.projects[0] if win.store.projects else None)
if project is None:
    raise SystemExit("没有项目，跳过截图")

win.open_project(project)
app.processEvents()
win.nav_bedrock.click()
# 启动期的「恢复上次页面」是延迟执行的，等它跑完再截，否则会截到中途的页面
time.sleep(1.2)
for _ in range(30):
    app.processEvents()
    time.sleep(0.03)

out1 = os.path.join(TOOL, "tests", "bedrock_page_1024warn.png")
win.grab().save(out1)
print("saved", out1)

panel = win.bedrock_panel
idx = panel.combo_scale.findData(256)
panel.combo_scale.setCurrentIndex(idx)
for _ in range(20):
    app.processEvents()
    time.sleep(0.03)
out2 = os.path.join(TOOL, "tests", "bedrock_page_256.png")
win.grab().save(out2)
print("saved", out2)
print("src", panel.edit_src.text())
print("out", panel.edit_out.text())
print("hint", panel.lbl_hint.text()[:60])

# 高级选项展开后的样子
panel.chk_adv.setChecked(True)
for _ in range(20):
    app.processEvents()
    time.sleep(0.03)
out3 = os.path.join(TOOL, "tests", "bedrock_page_adv.png")
win.grab().save(out3)
print("saved", out3)
win.close()
