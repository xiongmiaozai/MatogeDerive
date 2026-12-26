# -*- coding: utf-8 -*-
"""用一个真实三件套（sand / _n / _s）跑「导入图片组 → 调参看效果」并出对比图。

用法：
  python tests\shot_sand_group.py
"""
import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))

import numpy as np
from PIL import Image as PILImage
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

# 离屏跑不弹模态框：一律按「是」「知道了」应答
QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.Yes)
QMessageBox.information = staticmethod(lambda *a, **k: QMessageBox.Ok)
QMessageBox.warning = staticmethod(lambda *a, **k: QMessageBox.Ok)

import legacy.seam_core as seam_core  # noqa: E402
from legacy.seam_panel import SeamPanel  # noqa: E402

SRC = Path(r"D:\mc\光影开发\03_材质工作区\发布\测试")
FILES = [SRC / "sand.png", SRC / "sand_n.png", SRC / "sand_s.png"]
OUT = HERE / "tests" / "sand_group_page.png"
CMP = HERE / "tests" / "sand_seam_compare.png"


def tile(arr: np.ndarray, px: int = 320, label: str = "") -> PILImage.Image:
    img = PILImage.fromarray(np.ascontiguousarray(arr), "RGBA").resize((px, px), PILImage.LANCZOS)
    return img


def main() -> int:
    app = QApplication.instance() or QApplication(sys.argv)

    # ---- 1) 算法层：原图 / band72 / band140 平铺对比 ----
    base = FILES[0]
    orig = sc.tile_preview(base, 512)
    b72 = np.asarray(PILImage.fromarray(np.ascontiguousarray(
        sc.preview_wrap(base, "base", 72, 3, {"seed": 3}, max_side=512)), "RGBA"))
    b140 = np.asarray(PILImage.fromarray(np.ascontiguousarray(
        sc.preview_wrap(base, "base", 140, 3, {"seed": 3}, max_side=512)), "RGBA"))
    tiles = [tile(orig), tile(b72), tile(b140)]
    gap = 10
    w = sum(t.width for t in tiles) + gap * (len(tiles) + 1)
    h = tiles[0].height + gap * 2
    sheet = PILImage.new("RGBA", (w, h), (32, 32, 36, 255))
    x = gap
    for t in tiles:
        sheet.paste(t, (x, gap))
        x += t.width + gap
    CMP.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(CMP)
    print("compare:", CMP, sheet.size, flush=True)
    for name, arr in (("原图", orig), ("band72", b72), ("band140", b140)):
        m = sc.seam_metrics(arr[..., :3])
        print(f"  {name}: lr={m['lr']:.3f} tb={m['tb']:.3f} band={m['band']:.3f}", flush=True)

    # ---- 2) 界面层：导入图片组 → 预览 → 截一张 ----
    panel = SeamPanel(None, None)
    panel.resize(1500, 900)
    panel.show()
    panel.import_files([str(p) for p in FILES])
    app.processEvents()
    print("items:", [(i["group"], i["channels"], i["size"]) for i in panel._items], flush=True)
    print("state:", panel.lbl_state.text(), flush=True)
    print("preview ok:", panel._preview_pix is not None and not panel._preview_pix.isNull(), flush=True)
    print("cap:", panel.lbl_preview_cap.text().replace("\n", " | "), flush=True)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    panel.grab().save(str(OUT))
    print("page shot:", OUT, OUT.stat().st_size, flush=True)
    panel.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

