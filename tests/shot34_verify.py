# -*- coding: utf-8 -*-
"""截图：真实产物跑完自检后的基岩页（日志里带自检结论）。"""
import json
import shutil
import sys
import tempfile
from pathlib import Path

TOOL = Path(r"D:\mc\光影开发\05_工具\多分辨率转化")
sys.path.insert(0, str(TOOL))

from PySide6.QtWidgets import QApplication  # noqa: E402

app = QApplication.instance() or QApplication(sys.argv)

import derive_app as da  # noqa: E402

backup = Path(tempfile.mkdtemp(prefix="shot34_"))
for name in ("projects.json", "settings.json"):
    src = TOOL / name
    if src.is_file():
        shutil.copy2(src, backup / name)

try:
    win = da.MainWindow()
    win.resize(1440, 900)
    win.show()
    app.processEvents()

    projects = win.store.all() if hasattr(win.store, "all") else []
    target = None
    for p in projects:
        if "南柯" in str(p.get("name") or ""):
            target = p
            break
    if target is None and projects:
        target = projects[0]
    if target:
        win.open_project(win.store.get(target["id"]))
        app.processEvents()
    win.nav_bedrock.click()
    app.processEvents()

    panel = win.bedrock_panel
    real_out = TOOL / "项目" / "基岩转化" / "南柯一梦1024ultra-1.20.1-ZekoH2026.12.10 [Bedrock] 256x"
    if real_out.is_dir():
        panel.edit_out.setText(str(real_out))
        panel.last_out = real_out
        panel.btn_verify.setEnabled(True)
        app.processEvents()
        panel.verify_now()
        app.processEvents()

    for _ in range(6):
        app.processEvents()
    win.grab().save(str(TOOL / "tests" / "bedrock_page_verify.png"))
    print("saved", TOOL / "tests" / "bedrock_page_verify.png")
    print("state:", panel.lbl_state.text())
    # 与 derive_app.main() 相同的收尾：不走这段的话，Qt6.12 会在解释器退出阶段
    # 抛 0xC0000409（只影响测试脚本，正式入口 main() 里本来就有）
    import gc
    win.close()
    win.deleteLater()
    app.processEvents()
    del win
    gc.collect()
    app.processEvents()
finally:
    for name in ("projects.json", "settings.json"):
        bak = backup / name
        if bak.is_file():
            shutil.copy2(bak, TOOL / name)
