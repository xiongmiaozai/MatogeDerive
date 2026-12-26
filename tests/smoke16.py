"""smoke16：验证 GUI 派生参数会继承迁移镜像的目标版本信息。

覆盖：
1) read_source_meta 对镜像（有 .matoge.json + min/max_format）与母版（无标注）的判定
2) _build_params 在镜像源下：pack_format/min/max 取自源 mcmeta、extra_desc 带版本号
3) _build_params 在母版源下：沿用界面手填值、extra_desc 为空
"""
import os
import sys
import json
import tempfile
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
TOOL = Path(r"D:\mc\光影开发\05_工具\多分辨率转化")
sys.path.insert(0, str(TOOL))

tmp = Path(tempfile.mkdtemp(prefix="smoke16_"))
import store.project_store as pstore
import store.settings_store as sset
pstore.PROJECT_FILE = tmp / "projects.json"
sset.SETTINGS_FILE = tmp / "settings.json"

from PySide6.QtCore import QSettings
QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, str(tmp / "qs"))
QSettings.setPath(QSettings.NativeFormat, QSettings.UserScope, str(tmp / "qs"))
try:
    QSettings.setDefaultFormat(QSettings.IniFormat)
except Exception:
    pass

import derive_app
from PySide6.QtWidgets import QApplication

app = QApplication.instance() or QApplication([])


def make_pack(path: Path, mcmeta: dict, matoge: dict | None) -> Path:
    (path / "assets" / "minecraft" / "textures" / "block").mkdir(parents=True, exist_ok=True)
    (path / "pack.mcmeta").write_text(json.dumps({"pack": mcmeta}, ensure_ascii=False), encoding="utf-8")
    if matoge:
        (path / ".matoge.json").write_text(json.dumps(matoge, ensure_ascii=False), encoding="utf-8")
    return path


mirror = make_pack(
    tmp / "Matoge_Hibiki 1024x Pre-alpha（Dev）1.2",
    {"pack_format": 15, "min_format": 65, "max_format": 88, "description": "镜像"},
    {"role": "migrated", "target_version": "26.3", "source_version": "1.20.1"},
)
mother = make_pack(
    tmp / "mother",
    {"pack_format": 15, "min_format": 65, "max_format": 97, "description": "母版"},
    None,
)

win = derive_app.MainWindow()

# 镜像：区间与标注来自源包
win.edit_source.setText(str(mirror))
p = win._build_params(256)
assert p["pack_format"] == 15, p["pack_format"]
assert p["min_format"] == 65, p["min_format"]
assert p["max_format"] == 88, p["max_format"]
assert p["extra_desc"] == "§e[26.3 迁移镜像派生]", p["extra_desc"]
print("镜像参数:", {k: p[k] for k in ("pack_format", "min_format", "max_format", "extra_desc")})

# 母版：沿用界面值、无标注
win.edit_source.setText(str(mother))
p2 = win._build_params(256)
assert p2["min_format"] == win.spin_min.value(), p2["min_format"]
assert p2["max_format"] == win.spin_max.value(), p2["max_format"]
assert p2["extra_desc"] == "", p2["extra_desc"]
print("母版参数:", {k: p2[k] for k in ("pack_format", "min_format", "max_format", "extra_desc")})

win.close()
print("smoke16 OK")
