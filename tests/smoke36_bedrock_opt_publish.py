# -*- coding: utf-8 -*-
"""换算口径按项目记忆 + 发布落点（产物 + .mcpack 归档）。

1. 面板改任一项换算选项 → 立刻写进当前项目的 bedrock_opt，重开项目原样还原。
2. 点「发布」把产物目录 + .mcpack + 发布说明落到 <发布根>/<PACK_FORMAT>/<尺寸档>/<包名>，同名旧版先删。
3. 出厂发布落点 = 开发盘 <根>/03_材质工作区/发布/bedrock（软件被拷走时退化到软件目录下）。
4. 设置里 保存位置 → 基岩版接管 有「基岩包发布落点」一行，读写都通。

跑法：python tests/smoke36_bedrock_opt_publish.py
"""
import json
import shutil
import sys
import tempfile
from pathlib import Path

TOOL = Path(r"D:\mc\光影开发\05_工具\多分辨率转化")
sys.path.insert(0, str(TOOL))

from PySide6.QtWidgets import QApplication  # noqa: E402

app = QApplication.instance() or QApplication(sys.argv)

import core.bedrock_convert as bc     # noqa: E402
import store.project_store as pstore   # noqa: E402
import store.settings_store as sset    # noqa: E402

# 关键：先把数据文件指到临时目录，再构造 MainWindow。
# 早前用「先备份、跑完再从文件还原」的办法，会被 close 之后的延迟落盘覆盖回去，
# 把 tmp 路径和测试改的选项留在真实的 settings.json / projects.json 里。
_DATA = Path(tempfile.mkdtemp(prefix="smoke36_data_"))
for _name in ("projects.json", "settings.json"):
    _src = TOOL / _name
    if _src.is_file():
        shutil.copy2(_src, _DATA / _name)
pstore.PROJECT_FILE = _DATA / "projects.json"
sset.SETTINGS_FILE = _DATA / "settings.json"

import derive_app as da          # noqa: E402

ok = fail = 0


def check(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1
        print(f"  [OK] {name}")
    else:
        fail += 1
        print(f"  [FAIL] {name} {extra}")


tmp = Path(tempfile.mkdtemp(prefix="smoke36_pub_"))
win = None
try:
    print("[1] 出厂发布落点推导")
    default_pub = sset.app_default_bedrock_publish()
    check("指向 03_材质工作区\\发布\\bedrock", default_pub.endswith(str(Path("03_材质工作区") / "发布" / "bedrock")),
          default_pub)
    check("是绝对路径", Path(default_pub).is_absolute())

    win = da.MainWindow()
    win.resize(1440, 900)
    win.show()
    app.processEvents()

    projects = list(getattr(win.store, "projects", []) or [])
    target = next((p for p in projects if "南柯" in str(p.get("name") or "")), projects[0] if projects else None)
    check("有可测项目", target is not None)
    if target:
        win.open_project(win.store.get(target["id"]))
        app.processEvents()
        panel = win.bedrock_panel

        print("[2] 改选项 → 项目记住")
        panel.spin_metal_max.setValue(200)        # 金属上限（唯一还留在主界面的金属口径）
        app.processEvents()
        panel.chk_sss.setChecked(False)
        app.processEvents()
        pid = win.project["id"]
        stored = win.store.get(pid) or {}
        check("项目里有 bedrock_opt", isinstance(stored.get("bedrock_opt"), dict), str(stored.get("bedrock_opt"))[:80])
        check("金属上限记住了 200", (stored.get("bedrock_opt") or {}).get("metal_max") == 200.0,
              str((stored.get("bedrock_opt") or {}).get("metal_max")))
        check("sss 记住了 False", (stored.get("bedrock_opt") or {}).get("sss") is False)
        check("downscale_to 在记录里", "downscale_to" in (stored.get("bedrock_opt") or {}))

        print("[3] 换到另一个项目再回来，选项还原")
        other = next((p2 for p2 in projects if p2.get("id") != pid), None)
        if other is not None:
            win.open_project(win.store.get(other["id"]))
            app.processEvents()
        win.open_project(win.store.get(pid))
        app.processEvents()
        check("金属上限还原为 200", panel.spin_metal_max.value() == 200, panel.spin_metal_max.value())
        check("SSS 还原为关", panel.chk_sss.isChecked() is False)

        print("[4] 发布：产物 + .mcpack + 说明落到 <根>/<格式版本>/<尺寸档>/<包名>")
        # 用一个小包代替真实 953 组产物：发布只关心复制 + 打包，不关心体积
        # （拿真实包一次要复 183 MB，串跑多个脚本时容易把测试进程拖到 Qt 收尾崩溃）
        real_out = tmp / "小样 [Bedrock] 256x"
        (real_out / "textures" / "blocks").mkdir(parents=True)
        (real_out / "manifest.json").write_text(json.dumps({
            "format_version": 2,
            "header": {"name": "小样 [Bedrock]", "uuid": "0" * 8 + "-0000-0000-0000-" + "0" * 12,
                       "version": [1, 2, 3], "min_engine_version": [1, 21, 30]},
            "modules": [{"type": "resources", "uuid": "1" * 8 + "-0000-0000-0000-" + "1" * 12,
                         "version": [1, 2, 3]}],
            "capabilities": ["pbr"],
        }), encoding="utf-8")
        (real_out / "textures" / "blocks" / "stone.tga").write_bytes(b"tga")
        check("小样产物在", real_out.is_dir())
        if real_out.is_dir():
            pub_root = tmp / "pub"
            win.app_settings.set("default_bedrock_publish", str(pub_root))
            panel.last_out = real_out
            app.processEvents()
            panel.publish()
            app.processEvents()
            side_dir = pub_root / str(bc.PACK_FORMAT) / "256x"
            dest = side_dir / real_out.name
            check("产物目录到了尺寸档位", dest.is_dir(), str(dest))
            check("manifest 在", (dest / "manifest.json").is_file())
            check("贴图在", (dest / "textures").is_dir())
            mcpack = side_dir / (real_out.name + ".mcpack")
            check(".mcpack 也在", mcpack.is_file())
            note = side_dir / (real_out.name + ".md")
            check("发布说明写出来了", note.is_file(), str(note))
            if note.is_file():
                txt = note.read_text(encoding="utf-8")
                check("说明写了尺寸档", "尺寸档：256x" in txt, txt[:120])
                check("说明写了 manifest 版本", "1.2.3" in txt)
                check("说明写了贴图组统计", "贴图组：" in txt)
                check("说明写了转换口径", "转换口径：" in txt)
                check("说明写了源包字段", "源包：" in txt)
            check("日志写了 manifest 版本", "1.2.3" in panel.log.toPlainText())
            check("日志有发布行", "已发布" in panel.log.toPlainText())

            print("[5] 同名再发一次：旧残留被清")
            stale = dest / "stale_old_file.txt"
            stale.write_text("old", encoding="utf-8")
            panel.publish()
            app.processEvents()
            check("旧残留被清掉", not stale.is_file())
            check("重发后产物仍在", (dest / "manifest.json").is_file())

        print("[6] 设置页有「基岩包发布落点」一行且读写通")
        dlg = da.SettingsDialog(win, win.app_settings)
        dlg.tabs.setCurrentIndex(2)
        app.processEvents()
        has_edit = hasattr(dlg, "edit_path_bedrock_publish")
        check("控件存在", has_edit)
        if has_edit:
            check("读到当前值", dlg.edit_path_bedrock_publish.text().strip() == str(tmp / "pub"),
                  dlg.edit_path_bedrock_publish.text())
            dlg.edit_path_bedrock_publish.setText(str(tmp / "pub2"))
            data = dlg._collect()
            check("_collect 带上了发布落点", str(data.get("default_bedrock_publish")) == str(tmp / "pub2"),
                  str(data.get("default_bedrock_publish")))
            dlg.edit_path_bedrock_publish.setText("")
            data2 = dlg._collect()
            check("清空也记成空串", str(data2.get("default_bedrock_publish")) == "")
        dlg.close()
        dlg.deleteLater()
        app.processEvents()
finally:
    if win is not None:
        import gc
        win.close()
        win.deleteLater()
        app.processEvents()
        del win
        gc.collect()
        app.processEvents()
    shutil.rmtree(tmp, ignore_errors=True)
    shutil.rmtree(_DATA, ignore_errors=True)

print(f"\nPASS={ok} FAIL={fail}")
sys.exit(1 if fail else 0)
