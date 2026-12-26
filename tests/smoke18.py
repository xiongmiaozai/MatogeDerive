"""smoke18：迁移对话框的进程与输出目录防护。

1) validate_output：容器名 / 等于源包 / 源包上级 / 源包里面 / 双 assets / 正常路径
2) 引擎进度输出：解析 [阶段] 与 [进度] 行，进度条能走到 100
3) 中止路径：kill 后 _on_finished 走 cancelled 分支、按钮复位
"""
import os
import sys
import tempfile
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
TOOL = Path(r"D:\mc\光影开发\05_工具\多分辨率转化")
sys.path.insert(0, str(TOOL))

tmp = Path(tempfile.mkdtemp(prefix="smoke18_"))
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

import ui.migrate_dialog as md
from PySide6.QtWidgets import QApplication
from PySide6.QtGui import QFont, QFontDatabase

app = QApplication.instance() or QApplication([])
for f in (r"C:\Windows\Fonts\msyh.ttc",):
    if Path(f).exists():
        QFontDatabase.addApplicationFont(f)
app.setFont(QFont("Microsoft YaHei UI", 10))

src = Path(r"D:\mc\光影开发\03_材质工作区\发布\1.20.1\Matoge_Hibiki 1024x Pre-alpha（Dev）1.2")
pub = Path(r"D:\mc\光影开发\03_材质工作区\发布")

# --- 1) 输出目录校验
cases = [
    (src, pub, False, "容器名：发布根"),
    (src, src, False, "等于源包"),
    (src, src.parent, False, "源包的上级"),
    (src, src / "inner", False, "源包里面"),
    (src, pub / "26.2", True, "只差一层包名（软提醒）"),
    (src, pub / "26.2" / src.name, True, "规范路径"),
]
for source, out, expect_ok, label in cases:
    ok, msg = md.validate_output(source, out)
    flag = "OK" if ok == expect_ok else "FAIL"
    print(f"[{flag}] {label}: ok={ok} msg={msg[:60]}")
    assert ok == expect_ok, label

# --- 2) 引擎进度（预检 + 真正落盘到临时目录）
dlg = md.MigrateDialog(None, str(src), None)
dlg.combo_root.setEditText(r"D:\mc\PCL\.minecraft")
dlg._scan_versions()
dlg.wait_versions(15000)  # 版本扫描是后台线程，等它落地再读下拉
idx = next(i for i in range(dlg.combo_ver.count())
           if (dlg.combo_ver.itemData(i, md.Qt.UserRole) or {}).get("version_id") == "26.2")
dlg.combo_ver.setCurrentIndex(idx)
out_dir = tmp / "26.2" / src.name
dlg.edit_out.setText(str(out_dir))
dlg._run(apply=True)
assert dlg.proc is not None
assert not dlg.btn_apply.isEnabled(), "运行中生成按钮应禁用"
assert dlg.btn_stop.isEnabled(), "运行中停止按钮应启用"
assert not dlg.edit_out.isEnabled(), "运行中参数应锁住"

loop = QEventLoop()
dlg.proc.finished.connect(loop.quit)
QTimer.singleShot(300000, loop.quit)
loop.exec()

print("进度条:", dlg.progress.value(), "/", dlg.progress.maximum(), "| 状态:", dlg.lbl_state.text())
assert dlg.progress.value() == 100, dlg.progress.value()
assert dlg.lbl_state.text() == "完成", dlg.lbl_state.text()
assert dlg.btn_apply.isEnabled() and not dlg.btn_stop.isEnabled(), "结束后按钮没复位"
assert dlg.btn_open_out.isEnabled(), "完成后应能打开输出目录"
assert (out_dir / "pack.mcmeta").is_file(), "没有产出 pack.mcmeta"
assert (out_dir / ".matoge.json").is_file(), "没有产出 .matoge.json"
files = sum(1 for _ in out_dir.rglob("*") if _.is_file())
print("产出文件数:", files)
# 母包 2026-12-26 现状 3248 个文件，迁到 26.2 后剩 2835（旧路径被清理、母版专属项跳过）。
# 阈值留一档余量即可，别写死成 2900——母包内容一变就误报。
assert files > 2700, files

# --- 3) 中止：再跑一次，跑起来就 kill
dlg.edit_out.setText(str(tmp / "26.2b" / src.name))
dlg._run(apply=True)
assert dlg.proc is not None
loop2 = QEventLoop()
dlg.proc.finished.connect(loop2.quit)
QTimer.singleShot(1200, dlg.proc.kill)
QTimer.singleShot(120000, loop2.quit)
dlg._cancelled = True          # 等价于点了「停止」并确认
loop2.exec()
print("中止后状态:", dlg.lbl_state.text(), "| 进度:", dlg.progress.value())
assert dlg.btn_apply.isEnabled(), "中止后按钮没复位"

dlg.close()
print("smoke18 OK")
