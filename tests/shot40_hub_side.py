# -*- coding: utf-8 -*-
"""项目页右侧上下文栏：空态 / 选中态各一张，并验证「单击只选中、不跳页」。

用 QTest 真实点击卡片中心，不是直接调函数——要证明 itemClicked 这条路真的没跳页。
"""
import os
import sys
import time

TOOL = r"D:\mc\光影开发\05_工具\多分辨率转化"
sys.path.insert(0, TOOL)
os.chdir(TOOL)
os.environ.pop("QT_QPA_PLATFORM", None)

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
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
win.show_hub()
settle()

print("卡片数:", win.hub_list.count())
print("侧栏初始页:", win.hub_side_stack.currentIndex())

p1 = os.path.join(TOOL, "tests", "hub_side_empty.png")
win.grab().save(p1)
print("saved", p1)

if win.hub_list.count():
    item = win.hub_list.item(0)
    rect = win.hub_list.visualItemRect(item)
    QTest.mouseClick(win.hub_list.viewport(), Qt.LeftButton, Qt.NoModifier, rect.center())
    settle()
    print("单击后 stack index:", win.stack.currentIndex(), "(0 = 还在项目页，正确)")
    print("单击后侧栏页:", win.hub_side_stack.currentIndex(), "(1 = 选中态)")
    print("侧栏项目:", win.lbl_side_name.text())
    print("支持版本:", win._side_values["span"].text())
    print("目标尺寸:", win._side_values["res"].text())
    print("上次派生:", win._side_values["last"].text())
    p2 = os.path.join(TOOL, "tests", "hub_side_picked.png")
    win.grab().save(p2)
    print("saved", p2)

win.close()
