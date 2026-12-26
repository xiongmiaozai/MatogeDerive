# -*- coding: utf-8 -*-
"""基岩页的反向入口（按钮 → 选基岩包 → 还原成 Java 包）。"""
import json
import shutil
import sys
import tempfile
import time
from pathlib import Path

import numpy as np
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QFileDialog

TOOL = Path(__file__).resolve().parent.parent
TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TOOL))
sys.path.insert(0, str(TESTS))

import core.bedrock_convert as bc     # noqa: E402
import store.project_store as pstore   # noqa: E402
import store.settings_store as sset    # noqa: E402

ok = fail = 0


def check(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1
        print(f"  [OK] {name}")
    else:
        fail += 1
        print(f"  [FAIL] {name} {extra}")


def rgba(r, g, b, a, size=(64, 64)):
    arr = np.zeros((size[1], size[0], 4), np.uint8)
    arr[..., 0], arr[..., 1], arr[..., 2], arr[..., 3] = r, g, b, a
    return arr


def write_png(path: Path, arr: np.ndarray) -> None:
    from PIL import Image
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(arr, "RGBA").save(path)


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="smoke38_"))
    # 数据文件指到临时目录（照 smoke36 的做法，避免污染真实 settings/projects）
    pstore.PROJECT_FILE = tmp / "projects.json"
    sset.SETTINGS_FILE = tmp / "settings.json"
    for src_file, dst in ((TOOL / "projects.json", pstore.PROJECT_FILE),
                          (TOOL / "settings.json", sset.SETTINGS_FILE)):
        if src_file.is_file():
            shutil.copy2(src_file, dst)

    java_src = tmp / "java_in"
    block = java_src / "assets" / "minecraft" / "textures" / "block"
    block.mkdir(parents=True)
    (java_src / "pack.mcmeta").write_text('{"pack":{"pack_format":15}}', encoding="utf-8")
    write_png(block / "stone.png", rgba(128, 128, 128, 255))
    write_png(block / "stone_s.png", rgba(100, 0, 0, 255))
    write_png(block / "stone_n.png", rgba(128, 127, 255, 255))
    write_png(block / "gold_block.png", rgba(230, 190, 60, 255))
    write_png(block / "gold_block_s.png", rgba(60, 230, 0, 255))
    write_png(block / "gold_block_n.png", rgba(128, 128, 255, 255))

    bed = tmp / "bed_src" / "南柯小样 [Bedrock] 256x"
    bc.convert_pack(java_src, bed, pack_name="南柯小样", options={"workers": 1})
    check("先备好一个基岩包", (bed / "manifest.json").is_file())

    import derive_app as da
    app = QApplication.instance() or QApplication(sys.argv)
    win = da.MainWindow()
    win.show()
    app.processEvents()
    win.show_bedrock()
    app.processEvents()
    panel = win.bedrock_panel

    print("[1] 按钮存在且默认可用")
    check("有「反向还原」按钮", hasattr(panel, "btn_reverse"))
    check("按钮默认可点", panel.btn_reverse.isEnabled())
    check("tooltip 说明反解内容", "LabPBR" in panel.btn_reverse.toolTip())

    print("[2] 走一遍：选基岩包 → 还原到上层目录")
    out_parent = tmp / "java_out"
    out_parent.mkdir()
    answers = [str(bed), str(out_parent)]
    orig = QFileDialog.getExistingDirectory
    QFileDialog.getExistingDirectory = staticmethod(lambda *a, **k: answers.pop(0) if answers else "")
    try:
        panel.reverse_pack_once()
        app.processEvents()
        check("跑起来时按钮禁用", not panel.btn_reverse.isEnabled() or not panel.is_busy())
        deadline = time.time() + 30
        while panel.is_busy() and time.time() < deadline:
            app.processEvents()
            time.sleep(0.05)
        app.processEvents()
    finally:
        QFileDialog.getExistingDirectory = orig

    check("跑完了", not panel.is_busy())
    dest = out_parent / f"{bed.name} [Java]"
    check("输出包在 <上层>/<包名> [Java]", dest.is_dir(), str(dest))
    jb = dest / "assets" / "minecraft" / "textures" / "block"
    check("stone.png 还原", (jb / "stone.png").is_file())
    check("stone_s.png 还原", (jb / "stone_s.png").is_file())
    check("stone_n.png 还原", (jb / "stone_n.png").is_file())
    check("pack.mcmeta 是 15",
          json.loads((dest / "pack.mcmeta").read_text(encoding="utf-8"))["pack"]["pack_format"] == 15)
    log = panel.log.toPlainText()
    check("日志有还原完成", "还原完成" in log, log[-200:])
    check("日志给了口径提示", "金属 F0" in log)
    check("last_out 指到 Java 包", str(panel.last_out) == str(dest), str(panel.last_out))
    check("打开输出目录解锁", panel.btn_open_out.isEnabled())
    check("按钮恢复可点", panel.btn_reverse.isEnabled())

    print("[3] 选了个没有 textures 的目录：直接挡下来")
    answers = [str(tmp), str(out_parent)]
    QFileDialog.getExistingDirectory = staticmethod(lambda *a, **k: answers.pop(0) if answers else "")
    warned = []
    orig_warn = da.QMessageBox.warning
    da.QMessageBox.warning = staticmethod(lambda *a, **k: warned.append(a[1] if len(a) > 1 else ""))
    try:
        panel.reverse_pack_once()
        app.processEvents()
    finally:
        QFileDialog.getExistingDirectory = orig
        da.QMessageBox.warning = orig_warn
    check("弹了「不是基岩包」", any("不是基岩包" in str(w) for w in warned), str(warned))
    check("没有起线程", not panel.is_busy())

    win.close()
    win.deleteLater()
    app.processEvents()
    shutil.rmtree(tmp, ignore_errors=True)
    print(f"\nPASS={ok} FAIL={fail}")
    return 1 if fail else 0


if __name__ == "__main__":
    sys.exit(main())
