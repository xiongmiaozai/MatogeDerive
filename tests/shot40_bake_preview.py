# -*- coding: utf-8 -*-
"""抓「烘焙预览」真实截图：128 档下连续模式的三档坡度（offscreen 中文全方框，必须真实平台）。"""
import os
import sys
import time

TOOL = r"D:\mc\光影开发\05_工具\多分辨率转化"
sys.path.insert(0, TOOL)
os.chdir(TOOL)
os.environ.pop("QT_QPA_PLATFORM", None)

from PySide6.QtWidgets import QApplication  # noqa: E402

app = QApplication(sys.argv)

import ui.theme as theme  # noqa: E402
from ui.bake_preview import BakePreviewDialog  # noqa: E402

PACK = r"D:\mc\光影开发\05_工具\多分辨率转化\项目\源包\南柯一梦1024ultra-1.20.1-ZekoH2026.12.10"


def pump(n=25):
    for _ in range(n):
        app.processEvents()
        time.sleep(0.03)


def shot(dlg, name):
    pump()
    p = os.path.join(TOOL, "tests", name)
    dlg.grab().save(p)
    print("saved", p, f"real={dlg._real}", dlg.lbl_stat.text())


dlg = BakePreviewDialog(None, pack_dir=PACK, levels=5, soft=0.6, strength=30,
                        blend=1.0, side=128, mode="smooth")
dlg.setStyleSheet(theme.qss("light", "blue"))
dlg.show()
shot(dlg, "bake_preview_128.png")

dlg.sl_strength.setValue(60)
shot(dlg, "bake_preview_128_mid.png")

dlg.sl_strength.setValue(100)
shot(dlg, "bake_preview_128_max.png")
dlg.close()
print("files", len(dlg._files))

