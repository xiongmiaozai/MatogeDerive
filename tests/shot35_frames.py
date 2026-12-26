# -*- coding: utf-8 -*-
"""截图：基岩页（捷径源省略号 + 三帧锯片日志）与设置页「基岩版接管」分组。"""
import shutil
import sys
import tempfile
from pathlib import Path

TOOL = Path(r"D:\mc\光影开发\05_工具\多分辨率转化")
sys.path.insert(0, str(TOOL))

from PySide6.QtWidgets import QApplication  # noqa: E402

app = QApplication.instance() or QApplication(sys.argv)

import derive_app as da  # noqa: E402

backup = Path(tempfile.mkdtemp(prefix="shot35_"))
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
        panel.btn_verify.setEnabled(True)
        panel._say("锯片 stonecutter2_saw 已按基岩 3 帧重排（64×192）")
        panel._say("床 light_gray → silver 改名完成，旧 light_gray 残留已清理（4 个）")
        panel._say("本轮全量 953 组 42.7s（8 线程；此前单线程 128.4s）")
        app.processEvents()

    for _ in range(6):
        app.processEvents()
    shot = TOOL / "tests" / "bedrock_page_frames.png"
    win.grab().save(str(shot))
    print("saved", shot)

    dlg = da.SettingsDialog(win, win.app_settings)
    dlg.tabs.setCurrentIndex(2)     # 保存位置
    dlg.show()
    app.processEvents()
    for _ in range(4):
        app.processEvents()
    shot2 = TOOL / "tests" / "settings_bedrock_group.png"
    dlg.grab().save(str(shot2))
    print("saved", shot2)

    import gc
    dlg.close()
    dlg.deleteLater()
    win.close()
    win.deleteLater()
    app.processEvents()
    del dlg, win
    gc.collect()
    app.processEvents()
finally:
    for name in ("projects.json", "settings.json"):
        bak = backup / name
        if bak.is_file():
            shutil.copy2(bak, TOOL / name)
