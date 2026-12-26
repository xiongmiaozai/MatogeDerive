# -*- coding: utf-8 -*-
"""截图：基岩页「反向还原」按钮 + 一次真实小样还原的日志。"""
import shutil
import sys
import tempfile
import time
from pathlib import Path

import numpy as np
from PIL import Image
from PySide6.QtWidgets import QApplication, QFileDialog

TOOL = Path(r"D:\mc\光影开发\05_工具\多分辨率转化")
sys.path.insert(0, str(TOOL))

app = QApplication.instance() or QApplication(sys.argv)

import core.bedrock_convert as bc     # noqa: E402
import derive_app as da          # noqa: E402
import store.project_store as project_store   # noqa: E402
import store.settings_store as settings_store    # noqa: E402

tmp = Path(tempfile.mkdtemp(prefix="shot38_"))
pstore.PROJECT_FILE = tmp / "projects.json"
sset.SETTINGS_FILE = tmp / "settings.json"
for name in ("projects.json", "settings.json"):
    src = TOOL / name
    if src.is_file():
        shutil.copy2(src, pstore.PROJECT_FILE if name == "projects.json" else sset.SETTINGS_FILE)


def rgba(r, g, b, a):
    arr = np.zeros((64, 64, 4), np.uint8)
    arr[..., 0], arr[..., 1], arr[..., 2], arr[..., 3] = r, g, b, a
    return arr


java_src = tmp / "src" / "南柯小样"
block = java_src / "assets" / "minecraft" / "textures" / "block"
block.mkdir(parents=True)
(java_src / "pack.mcmeta").write_text('{"pack":{"pack_format":15}}', encoding="utf-8")
for name, color, spec, nrm in (
    ("stone", (128, 128, 128, 255), (100, 0, 0, 255), (128, 127, 255, 255)),
    ("gold_block", (230, 190, 60, 255), (60, 230, 0, 255), (128, 128, 255, 255)),
    ("glowstone", (255, 235, 160, 255), (40, 0, 0, 254), (128, 128, 255, 255)),
    ("oak_log", (120, 90, 60, 255), (200, 0, 0, 255), (128, 130, 255, 255)),
):
    Image.fromarray(rgba(*color), "RGBA").save(block / f"{name}.png")
    Image.fromarray(rgba(*spec), "RGBA").save(block / f"{name}_s.png")
    Image.fromarray(rgba(*nrm), "RGBA").save(block / f"{name}_n.png")

bed = tmp / "bed" / "南柯小样 [Bedrock] 256x"
bc.convert_pack(java_src, bed, pack_name="南柯小样", options={"workers": 1})

out_parent = tmp / "java_out"
out_parent.mkdir()

win = None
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

    answers = [str(bed), str(out_parent)]
    orig = QFileDialog.getExistingDirectory
    QFileDialog.getExistingDirectory = staticmethod(lambda *a, **k: answers.pop(0) if answers else "")
    try:
        panel.reverse_pack_once()
        app.processEvents()
        deadline = time.time() + 60
        while panel.is_busy() and time.time() < deadline:
            app.processEvents()
            time.sleep(0.05)
        app.processEvents()
    finally:
        QFileDialog.getExistingDirectory = orig

    for _ in range(6):
        app.processEvents()
    shot = TOOL / "tests" / "bedrock_page_reverse.png"
    win.grab().save(str(shot))
    print("saved", shot)
    print("log tail:", panel.log.toPlainText().strip().splitlines()[-4:])
finally:
    import gc
    if win is not None:
        win.close()
        win.deleteLater()
        app.processEvents()
        win = None
        gc.collect()
        app.processEvents()
    shutil.rmtree(tmp, ignore_errors=True)
