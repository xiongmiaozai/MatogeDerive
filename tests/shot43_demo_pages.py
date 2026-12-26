# -*- coding: utf-8 -*-
"""补拍演示片缺少的两页：尺寸转化页、版本转化页（真实项目、真实平台）。"""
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

# 启动期「恢复上次页面」延迟执行，先等它跑完
time.sleep(1.2)
for _ in range(30):
    app.processEvents()
    time.sleep(0.03)


def shot(name: str, nav) -> None:
    nav.click()
    for _ in range(40):
        app.processEvents()
        time.sleep(0.03)
    path = os.path.join(TOOL, "tests", name)
    win.grab().save(path)
    print("saved", path)


shot("demo_projects.png", win.nav_projects)
shot("demo_derive.png", win.nav_derive)
shot("demo_migrate.png", win.nav_migrate)
win.close()
print("done")
