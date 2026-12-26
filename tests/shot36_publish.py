# -*- coding: utf-8 -*-
"""截图：基岩页「发布」按钮 + 设置页「基岩包发布落点」一行。"""
import shutil
import sys
import tempfile
from pathlib import Path

TOOL = Path(r"D:\mc\光影开发\05_工具\多分辨率转化")
sys.path.insert(0, str(TOOL))

from PySide6.QtWidgets import QApplication  # noqa: E402

app = QApplication.instance() or QApplication(sys.argv)

import derive_app as da  # noqa: E402

backup = Path(tempfile.mkdtemp(prefix="shot36_"))
for name in ("projects.json", "settings.json"):
    src = TOOL / name
    if src.is_file():
        shutil.copy2(src, backup / name)

win = None
dlg = None
try:
    win = da.MainWindow()
    win.resize(1440, 900)
    win.show()
    app.processEvents()

    projects = list(getattr(win.store, "projects", []) or [])
    target = next((p for p in projects if "南柯" in str(p.get("name") or "")), projects[0] if projects else None)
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
        for btn in (panel.btn_verify, panel.btn_install, panel.btn_publish, panel.btn_mcpack,
                    panel.btn_open_out):
            btn.setEnabled(True)
    panel._say("口径（金属判定 / 尺寸 / SSS / 法线）按项目记忆：改一项就存，换项目再回来还原")
    panel._say("「发布」= 产物 + .mcpack 归档到 03_材质工作区\\发布\\bedrock\\1.21.30")
    app.processEvents()
    for _ in range(6):
        app.processEvents()
    shot = TOOL / "tests" / "bedrock_page_publish.png"
    win.grab().save(str(shot))
    print("saved", shot)

    dlg = da.SettingsDialog(win, win.app_settings)
    dlg.tabs.setCurrentIndex(2)
    dlg.show()
    app.processEvents()
    for _ in range(4):
        app.processEvents()
    shot2 = TOOL / "tests" / "settings_publish_row.png"
    dlg.grab().save(str(shot2))
    print("saved", shot2)
finally:
    import gc
    for obj in (dlg, win):
        if obj is not None:
            obj.close()
            obj.deleteLater()
    app.processEvents()
    dlg = win = None
    gc.collect()
    app.processEvents()
    for name in ("projects.json", "settings.json"):
        bak = backup / name
        if bak.is_file():
            shutil.copy2(bak, TOOL / name)
    shutil.rmtree(backup, ignore_errors=True)
