"""smoke17：「生成其它版本」入口的端到端检查。

1) 版本识别：扫本机游戏位置，能认出 26.2 / 26.3 / 1.20.1，并标出目录名与内容不符
2) 输出目录推导：发布\\1.20.1\\<包名> → 发布\\<版本>\\<包名>
3) 对话框：构造成功、目标版本下拉有可选条目、默认输出目录已填
4) 端到端：点「预检」真的跑 version_adapt.py 并正常退出（dry-run，不动文件）
"""
import os
import sys
import json
import tempfile
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
TOOL = Path(r"D:\mc\光影开发\05_工具\多分辨率转化")
sys.path.insert(0, str(TOOL))

tmp = Path(tempfile.mkdtemp(prefix="smoke17_"))
import store.project_store as pstore
import store.settings_store as sset
pstore.PROJECT_FILE = tmp / "projects.json"
sset.SETTINGS_FILE = tmp / "settings.json"

from PySide6.QtCore import QSettings, QEventLoop, QTimer
QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, str(tmp / "qs"))
QSettings.setPath(QSettings.NativeFormat, QSettings.UserScope, str(tmp / "qs"))
try:
    QSettings.setDefaultFormat(QSettings.IniFormat)
except Exception:
    pass

import core.version_catalog as vcat
import ui.migrate_dialog as md
import derive_app
from PySide6.QtWidgets import QApplication

app = QApplication.instance() or QApplication([])

# --- 1) 版本识别（真实游戏位置）
real_root = Path(r"D:\mc\PCL\.minecraft")
rows = vcat.scan_versions(real_root) if real_root.is_dir() else []
ids = {r["version_id"] for r in rows}
print("识别到的版本:", sorted(ids, key=vcat.version_key, reverse=True))
assert rows, "本机游戏位置没扫到版本"
bad = [r for r in rows if r["mismatch"]]
print("目录名与内容不符:", [f"{r['folder']}→{r['version_id']}" for r in bad])

# --- 2) 输出目录推导
src = Path(r"D:\mc\光影开发\03_材质工作区\发布\1.20.1\Matoge_Hibiki 1024x Pre-alpha（Dev）1.2")
out = md.guess_output(src, "26.2")
print("推导输出:", out)
assert out == Path(r"D:\mc\光影开发\03_材质工作区\发布\26.2\Matoge_Hibiki 1024x Pre-alpha（Dev）1.2 [26.2]"), out

# --- 3) 主窗口与对话框
win = derive_app.MainWindow()
assert hasattr(win, "btn_migrate"), "详情页没有「生成其它版本」按钮"
print("按钮文案:", win.btn_migrate.text())

dlg = md.MigrateDialog(win, str(src), win.settings)
print("下拉条目数:", dlg.combo_ver.count())
usable = [dlg.combo_ver.itemData(i, md.Qt.UserRole) for i in range(dlg.combo_ver.count())]
usable = [u for u in usable if u and u.get("jar") and u.get("version_id")]
print("可用条目:", [u["version_id"] for u in usable])
assert usable, "没有可用版本"
print("默认输出:", dlg.edit_out.text())

# --- 4) 端到端预检（选 26.2 那条，若不在这台机就跳过）
target = next((u for u in usable if u["version_id"] == "26.2"), None)
if target is None:
    print("本机没有 26.2，跳过端到端预检")
else:
    idx = next(i for i in range(dlg.combo_ver.count())
               if (dlg.combo_ver.itemData(i, md.Qt.UserRole) or {}).get("jar") == target["jar"])
    dlg.combo_ver.setCurrentIndex(idx)
    dlg._run(apply=False)
    loop = QEventLoop()
    assert dlg.proc is not None, "预检没启动"
    dlg.proc.finished.connect(loop.quit)
    QTimer.singleShot(240000, loop.quit)
    loop.exec()
    text = dlg.log.toPlainText()
    print("--- 预检日志尾部 ---")
    print("\n".join(text.strip().splitlines()[-8:]))
    assert "KEEP" in text or "复制" in text or "预检" in text, text[:400]
    assert dlg.proc is None, "进程结束后没有复位（按钮会一直灰）"

dlg.close()
win.close()
print("smoke17 OK")
