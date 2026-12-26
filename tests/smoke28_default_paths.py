# -*- coding: utf-8 -*-
"""smoke28：默认保存位置（项目文件夹 → 尺寸转化 / 版本转化）。

覆盖：
- settings_store 三个新键：默认值空、存取、清空
- 优先级链：界面手填 > 设置默认地址 > 项目文件夹\子目录 > 旧规则
- 多档派生时每档各自落在默认根下、目录名仍按 1024x→Mx
- 版本转化 set_home 后输出落在 <home>\<版本目录名>

真实数据（settings.json / projects.json）先备份、测完还原。

跑法：python tests/smoke28_default_paths.py
"""
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))

import store.settings_store as sset  # noqa: E402
import core.sync_pack_resolution as spr  # noqa: E402

FAILS = []


def check(name, cond, extra=""):
    if cond:
        print(f"  [OK] {name}")
    else:
        print(f"  [FAIL] {name} {extra}")
        FAILS.append(name)


def main() -> int:
    print("[1] settings_store 三个新键")
    tmp = Path(tempfile.mkdtemp(prefix="smoke28_"))
    store = sset.SettingsStore(tmp / "settings.json")
    for key in ("default_derive_out", "default_migrate_out"):
        check(f"{key} 默认空", store.get(key) == "", store.get(key))
    # 默认保存地址：出厂留空 = 跟随软件目录\项目（软件目录 = 本文件上一级）
    auto_root = sset.app_default_project_root()
    check("出厂默认保存地址 = <软件目录>\\项目", auto_root == str(sset.HERE / "项目"), auto_root)
    check("出厂留空（存储里是空串，实际生效走软件目录）", store.get("default_project_root") == "", store.get("default_project_root"))
    check("空值 → 生效值 = 软件目录\\项目", store.project_root() == auto_root, store.project_root())
    check("effective_project_root 跟随软件目录", sset.effective_project_root("") == auto_root)
    check("填了就用填的", sset.effective_project_root(r"D:\out\X") == r"D:\out\X")
    store.update(
        {
            "default_project_root": r"D:\out\项目",
            "default_derive_out": r"D:\out\尺寸",
            "default_migrate_out": r"D:\out\版本",
        }
    )
    again = sset.SettingsStore(tmp / "settings.json")
    check("落盘后可读回", again.get("default_project_root") == r"D:\out\项目", again.get("default_project_root"))
    again.update({"default_derive_out": "  "})
    check("清空后回到空串", sset.SettingsStore(tmp / "settings.json").get("default_derive_out") == "")
    again.update({"default_project_root": ""})
    check("清空默认保存地址 → 回到软件目录", sset.SettingsStore(tmp / "settings.json").project_root() == auto_root)

    print("[2] 界面上的优先级链")
    from PySide6.QtWidgets import QApplication
    import derive_app

    # 备份真实数据
    real = {}
    for name in ("settings.json", "projects.json"):
        path = HERE / name
        real[name] = path.read_bytes() if path.exists() else None

    app = QApplication.instance() or QApplication([])
    win = derive_app.MainWindow()
    try:
        pack = tmp / "Matoge_Hibiki 1024x Dev 1.2"
        (pack / "assets" / "minecraft").mkdir(parents=True)
        (pack / "pack.mcmeta").write_text('{"pack": {"pack_format": 15}}', encoding="utf-8")
        win.app_settings.update(
            {"default_project_root": "", "default_derive_out": "", "default_migrate_out": ""}
        )
        win.edit_source.setText(str(pack))
        win.edit_folder.setText("")
        win.project = {"id": "t", "name": "测试包", "folder": ""}
        win._compat_timer.stop()

        # 默认保存地址留空 = 跟随软件目录：<软件目录>\项目\<项目名>\尺寸转化
        legacy = spr.default_destination(pack, win.spin_target.value())
        win.autofill_dest()
        expect_auto = Path(sset.app_default_project_root()) / "测试包" / "尺寸转化" / legacy.name
        check("全空 → 跟随软件目录\\项目\\<项目名>\\尺寸转化", win.edit_dest.text().strip() == str(expect_auto), win.edit_dest.text())

        # 设置里的默认尺寸转化地址
        win.app_settings.update({"default_derive_out": str(tmp / "全局尺寸")})
        win.autofill_dest()
        check(
            "设了默认尺寸转化地址 → 落在它下面按旧命名",
            win.edit_dest.text().strip() == str(tmp / "全局尺寸" / legacy.name),
            win.edit_dest.text(),
        )

        # 项目文件夹优先于全局默认
        win.edit_folder.setText(str(tmp / "项目A"))
        win.autofill_dest()
        check(
            "项目文件夹 → <文件夹>\\尺寸转化\\<旧命名>",
            win.edit_dest.text().strip() == str(tmp / "项目A" / "尺寸转化" / legacy.name),
            win.edit_dest.text(),
        )
        check("_derive_base 认项目文件夹", str(win._derive_base()) == str(tmp / "项目A" / "尺寸转化"), win._derive_base())
        check("_migrate_base 认项目文件夹", str(win._migrate_base()) == str(tmp / "项目A" / "版本转化"), win._migrate_base())

        # 项目记录里的 folder（界面为空时用）
        win.edit_folder.setText("")
        win.project = {"id": "t", "name": "测试包", "folder": str(tmp / "项目B")}
        win.autofill_dest()
        check(
            "界面空 → 用项目记录里的 folder",
            win.edit_dest.text().strip() == str(tmp / "项目B" / "尺寸转化" / legacy.name),
            win.edit_dest.text(),
        )

        # 默认保存地址 + 项目名（都没填时兜底）
        win.project = {"id": "t", "name": "测试包", "folder": ""}
        win.app_settings.update({"default_project_root": str(tmp / "根"), "default_derive_out": ""})
        win.autofill_dest()
        check(
            "兜底：默认保存地址\\项目名\\尺寸转化",
            win.edit_dest.text().strip() == str(tmp / "根" / "测试包" / "尺寸转化" / legacy.name),
            win.edit_dest.text(),
        )

        print("[3] 多档：每档各自落在默认根下")
        win.project = {"id": "t", "name": "测试包", "folder": str(tmp / "项目A")}
        win.edit_folder.setText("")
        win._batch_total = 2
        for target in (256, 512):
            params = win._build_params(target)
            dest = params["destination"]
            expect = tmp / "项目A" / "尺寸转化" / spr.default_destination(pack, target).name
            check(f"{target}px 输出目录", dest is not None and Path(dest) == expect, dest)
        check("两档目录名不同（不互相覆盖）", spr.default_destination(pack, 256).name != spr.default_destination(pack, 512).name)
        # 默认保存地址留空也总有落点（软件目录\项目），不再回到引擎自己命名
        win.project = {"id": "t", "name": "测试包", "folder": ""}
        win.app_settings.update({"default_project_root": "", "default_derive_out": ""})
        params = win._build_params(256)
        expect_auto = Path(sset.app_default_project_root()) / "测试包" / "尺寸转化" / spr.default_destination(pack, 256).name
        check("没填默认地址 → destination 跟着软件目录", params["destination"] is not None and Path(params["destination"]) == expect_auto, params["destination"])

        print("[4] 版本转化 set_home")
        panel = win.migrate_panel
        panel._home = ""
        panel.edit_src.setText(str(pack))
        panel.items = [
            {
                "dir": str(pack),
                "jar": "",
                "version_id": "26.2",
                "pack_resource": 88,
                "folder": "26.2",
                "mismatch": False,
                "size_mb": 0.0,
                "error": "",
            }
        ]
        panel.combo_ver.clear()
        panel.combo_ver.addItem("26.2")
        from PySide6.QtCore import Qt as _Qt

        panel.combo_ver.setItemData(0, panel.items[0], _Qt.UserRole)
        panel._guess_out()
        legacy_out = panel.edit_out.text().strip()
        check("无 home → 旧规则（发布目录）", "26.2" in legacy_out, legacy_out)
        panel.set_home(str(tmp / "项目A" / "版本转化"))
        panel._guess_timer.stop()
        panel._guess_out()
        check(
            "有 home → <home>\\<版本目录名>",
            panel.edit_out.text().strip() == str(tmp / "项目A" / "版本转化" / Path(legacy_out).name),
            panel.edit_out.text(),
        )

        print("[5] 设置窗那一页")
        dialog = derive_app.SettingsDialog(win, win.app_settings)
        dialog._fill()
        dialog.edit_path_root.setText(str(tmp / "根"))
        dialog.edit_path_derive.setText(str(tmp / "尺寸"))
        dialog.edit_path_migrate.setText(str(tmp / "版本"))
        collected = dialog._collect()
        check("_collect 收三个键", collected["default_project_root"] == str(tmp / "根"), collected.get("default_project_root"))
        check("尺寸转化地址被收", collected["default_derive_out"] == str(tmp / "尺寸"))
        dialog._fill_defaults()
        check("恢复默认后三项清空", dialog.edit_path_root.text() == "" and dialog.edit_path_migrate.text() == "")
        dialog.close()
        dialog.deleteLater()
        app.processEvents()
    finally:
        win.project = None
        win.close()
        win.deleteLater()
        app.processEvents()
        for name, blob in real.items():
            path = HERE / name
            if blob is not None:
                path.write_bytes(blob)

    print()
    if FAILS:
        print(f"FAILED {len(FAILS)}: {FAILS}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
