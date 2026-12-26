# -*- coding: utf-8 -*-
"""离屏冒烟：SeamPanel 的「自选一组 → 调参看效果 → 应用」主流程。

用法（带 PySide6 的解释器）：
  python tests\smoke_seam_panel.py
"""
import os
import shutil
import sys
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))

from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

# 离屏跑不弹模态框：一律按「是」「知道了」应答
QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.Yes)
QMessageBox.information = staticmethod(lambda *a, **k: QMessageBox.Ok)
QMessageBox.warning = staticmethod(lambda *a, **k: QMessageBox.Ok)

from legacy.seam_panel import SeamPanel  # noqa: E402

PACK = Path(r"D:\mc\光影开发\03_材质工作区\发布\1.20.1\Matoge_Hibiki 1024x Pre-alpha（Dev）1.2")
BLOCKS = PACK / "assets" / "minecraft" / "textures" / "block"


def make_fixture(root: Path) -> Path:
    """自建测试素材：从 1024x 母包里拷 stone / oak_planks 的三件套。"""
    if root.is_dir() and any(root.glob("*.png")):
        return root
    root.mkdir(parents=True, exist_ok=True)
    for name in ("stone", "oak_planks"):
        for suf in ("", "_n", "_s"):
            src = BLOCKS / f"{name}{suf}.png"
            if src.is_file():
                shutil.copy2(src, root / src.name)
    return root


def pump(app, panel, limit=180.0):
    t0 = time.time()
    while panel.is_busy() and time.time() - t0 < limit:
        app.processEvents()
        time.sleep(0.02)


def main() -> int:
    app = QApplication.instance() or QApplication(sys.argv)
    panel = SeamPanel(None, None)
    panel.resize(1360, 820)
    panel.show()

    src = make_fixture(HERE / "tests" / "_seam_tmp")
    out = src / "out_ui"
    panel.set_source(str(src))
    panel.set_out_dir(str(out))
    print("rows before scan:", panel.table.rowCount(), flush=True)

    panel.start_scan()
    pump(app, panel, 120)
    print("scan rows:", panel.table.rowCount(), "state:", panel.lbl_state.text(), flush=True)
    if not panel.table.rowCount():
        print("FAIL: scan produced nothing", flush=True)
        panel.shutdown()
        return 1

    # 1) 名字筛选 + 勾选筛选结果
    panel.edit_filter.setText("stone")
    visible = panel._visible_rows()
    print("filter 'stone' visible:", visible, flush=True)
    panel._check_visible()
    print("checked after filter:", [i["group"] for i in panel._checked_items()], flush=True)
    panel.edit_filter.clear()

    # 2) 多选一组 → 预览
    panel.table.clearSelection()
    panel.table.selectRow(0)
    sel = panel.table.selectionModel()
    from PySide6.QtCore import QItemSelectionModel
    idx = panel.table.model().index(min(1, panel.table.rowCount() - 1), 1)
    sel.select(idx, QItemSelectionModel.Select | QItemSelectionModel.Rows)
    app.processEvents()
    print("selected:", [i["group"] for i in panel._selected_items()], flush=True)
    print("preview pix null?:", panel._preview_pix is None or panel._preview_pix.isNull(), flush=True)
    print("cap:", panel.lbl_preview_cap.text().replace("\n", " | "), flush=True)

    # 3) 调带宽 → 预览自动重算（走防抖定时器）
    before_cap = panel.lbl_preview_cap.text()
    panel.spin_band.setValue(140)
    t0 = time.time()
    while time.time() - t0 < 5:
        app.processEvents()
        time.sleep(0.02)
    print("cap changed after band tweak:", panel.lbl_preview_cap.text().splitlines()[0], flush=True)

    # 4) 应用选中组（不弹原地写回确认，走镜像输出）
    panel._view_mode = "pair"
    panel.apply_selection()
    pump(app, panel, 180)
    print("after apply:", panel.lbl_state.text(), flush=True)
    outs = sorted({p.name for p in out.rglob("*.png")}) if out.is_dir() else []
    print("outputs:", outs, flush=True)
    rep = panel.write_report()
    print("report:", rep[1].name if rep else None, flush=True)
    panel.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

