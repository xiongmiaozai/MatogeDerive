"""smoke19：诊断与审计链路。

1) excepthook 落 crash 日志（含环境、界面上下文、traceback）
2) Qt 消息捕获（坏样式表 → logs/qt_warnings.log）
3) audit.jsonl 追加
4) build_report 诊断包含环境/项目/目录树/最近日志
5) 迁移日志落盘（migrate_*.txt）
"""
import os
import sys
import json
import tempfile
import traceback
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
TOOL = Path(r"D:\mc\光影开发\05_工具\多分辨率转化")
sys.path.insert(0, str(TOOL))

tmp = Path(tempfile.mkdtemp(prefix="smoke19_"))
logs = tmp / "logs"

import store.diagnostics as diag
diag.LOG_DIR = logs
import ui.migrate_dialog as md
md.LOG_DIR = logs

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

from PySide6.QtWidgets import QApplication
from PySide6.QtGui import QFont, QFontDatabase

app = QApplication.instance() or QApplication([])
for f in (r"C:\Windows\Fonts\msyh.ttc",):
    if Path(f).exists():
        QFontDatabase.addApplicationFont(f)
app.setFont(QFont("Microsoft YaHei UI", 10))

import derive_app

# --- 1) excepthook
diag.install(app, context_provider=lambda: {"页面": "测试", "源包": r"D:\demo\pack"})
try:
    raise ValueError("故意抛出的测试异常")
except ValueError:
    exc_type, exc_value, exc_tb = sys.exc_info()
sys.excepthook(exc_type, exc_value, exc_tb)

crashes = sorted(logs.glob("crash_*.log"))
assert crashes, "没有生成崩溃日志"
text = crashes[0].read_text(encoding="utf-8")
for need in ("故意抛出的测试异常", "ValueError", "环境", "界面上下文", "traceback"):
    assert need in text, f"崩溃日志缺 {need}"
print("崩溃日志 OK:", crashes[0].name, len(text), "字节")

# --- 2) Qt 消息
app.setStyleSheet("QPushButton { color: ; }")   # 故意写坏
app.processEvents()
diag._qt_handler(2, None, "测试用 Qt 警告：样式表解析失败")   # 直接验证落盘逻辑
qt_log = logs / "qt_warnings.log"
assert qt_log.is_file(), "Qt 警告没落盘"
assert "测试用 Qt 警告" in qt_log.read_text(encoding="utf-8")
print("Qt 警告日志 OK:", qt_log.name)

# --- 3) audit
diag.audit("test.op", n=1, name="中文参数", nested={"a": [1, 2]})
lines = (logs / "audit.jsonl").read_text(encoding="utf-8").strip().splitlines()
assert len(lines) == 1, lines
rec = json.loads(lines[0])
assert rec["op"] == "test.op" and rec["nested"]["a"] == [1, 2], rec
print("审计 JSONL OK:", rec["op"])

# --- 4) 诊断包
src = Path(r"D:\mc\光影开发\03_材质工作区\发布\1.20.1\Matoge_Hibiki 1024x Pre-alpha（Dev）1.2")
publish = Path(r"D:\mc\光影开发\03_材质工作区\发布")
report = diag.build_report(project={"name": "Matoge_Hibiki 1024x", "source": str(src)},
                           extra={"界面": {"页面": "项目详情"}}, tree_root=publish)
for need in ("MatogeDerive 诊断包", "python", "当前项目", "目录结构", "1.20.1", "26.2"):
    assert need in report, f"诊断包缺 {need}"
print("诊断包 OK:", len(report), "字符")

# --- 5) 迁移日志落盘
dlg = md.MigrateDialog(None, str(src), None)
dlg.combo_root.setEditText(r"D:\mc\PCL\.minecraft")
dlg._scan_versions()
dlg.wait_versions(15000)  # 版本扫描是后台线程，等它落地再读下拉
idx = next(i for i in range(dlg.combo_ver.count())
           if (dlg.combo_ver.itemData(i, md.Qt.UserRole) or {}).get("version_id") == "26.2")
dlg.combo_ver.setCurrentIndex(idx)
dlg._run(apply=False)
assert dlg.proc is not None
loop = QEventLoop()
dlg.proc.finished.connect(loop.quit)
QTimer.singleShot(240000, loop.quit)
loop.exec()

mig_logs = sorted(logs.glob("migrate_*.txt"))
assert mig_logs, "迁移日志没有落盘"
content = mig_logs[0].read_text(encoding="utf-8")
assert "退出码" in content and "[阶段]" in content, content[:300]
print("迁移日志 OK:", mig_logs[0].name, len(content), "字节")

aud = [json.loads(x) for x in (logs / "audit.jsonl").read_text(encoding="utf-8").strip().splitlines()]
ops = [r["op"] for r in aud]
assert "migrate.start" in ops and "migrate.done" in ops, ops
print("迁移审计 OK:", ops)

dlg.close()
print("smoke19 OK")
