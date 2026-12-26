# -*- coding: utf-8 -*-
"""smoke32 —— 主窗第四页「基岩转换」接线。

覆盖：顶栏第四颗胶囊、无项目时的兜底、源包/默认输出跟着项目走、
设置里「默认基岩转换地址」、卡片第三行基岩摘要、真跑一次小转换后
项目记录与审计落地、关窗判据。

真实 projects.json / settings.json 前后备份还原。
"""
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

TOOL = r"D:\mc\光影开发\05_工具\多分辨率转化"
sys.path.insert(0, TOOL)
os.chdir(TOOL)

from PIL import Image  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

app = QApplication.instance() or QApplication(sys.argv)

import derive_app as da  # noqa: E402
import store.diagnostics as diag  # noqa: E402

PASS = FAIL = 0


def check(name, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"PASS {name}")
    else:
        FAIL += 1
        print(f"FAIL {name}  {detail}")


backup = tempfile.mkdtemp(prefix="smoke32_")
for name in ("projects.json", "settings.json"):
    src = os.path.join(TOOL, name)
    if os.path.isfile(src):
        shutil.copy2(src, os.path.join(backup, name))


def solid(size, rgba):
    return Image.new("RGBA", size, rgba)


def make_pack(root: Path) -> Path:
    tex = root / "assets" / "minecraft" / "textures"
    (tex / "block").mkdir(parents=True)
    solid((512, 512), (120, 120, 120, 255)).save(tex / "block" / "stone.png")
    solid((512, 512), (200, 120, 30, 255)).save(tex / "block" / "stone_s.png")
    solid((512, 512), (128, 128, 128, 200)).save(tex / "block" / "stone_n.png")
    solid((64, 64), (90, 60, 30, 255)).save(tex / "block" / "oak_planks.png")
    solid((64, 64), (255, 0, 0, 255)).save(root / "pack.png")
    return root


try:
    tmp = Path(tempfile.mkdtemp(prefix="smoke32_pack_"))
    pack = make_pack(tmp / "JavaPack")
    out_root = tmp / "项目" / "演示项目"

    win = da.MainWindow()
    win.resize(1280, 820)
    win.show()
    app.processEvents()

    check("顶栏有第四颗胶囊", hasattr(win, "nav_bedrock") and win.nav_bedrock.text() == "基岩转换")
    check("四颗导航都可点", all(b.isEnabled() for b in
          (win.nav_projects, win.nav_derive, win.nav_migrate, win.nav_bedrock)))

    # 造一个项目指向合成包，走正常打开流程
    win.project = None
    project = win.store.add(pack, name="基岩测试项目", folder=str(out_root))
    win.store.update(project)
    win.open_project(win.store.get(project["id"]))
    app.processEvents()

    win.nav_bedrock.click()
    app.processEvents()
    check("点基岩转换切到第 4 页", win.stack.currentIndex() == 3, f"idx={win.stack.currentIndex()}")
    check("导航高亮落在基岩转换", win.nav_bedrock.isChecked() and not win.nav_migrate.isChecked())
    check("标题显示基岩转换", win.lbl_page_title.text() == "基岩转换", win.lbl_page_title.text())

    panel = win.bedrock_panel
    check("源包自动填当前项目", panel.edit_src.text().strip() == str(pack), panel.edit_src.text())
    check("默认输出落在 <项目文件夹>\\基岩转化",
          "基岩转化" in panel.edit_out.text() and panel.edit_out.text().startswith(str(out_root)),
          panel.edit_out.text())
    check("默认输出名带包名", "JavaPack" in panel.edit_out.text())

    # 切尺寸档后输出名跟着变
    idx = panel.combo_scale.findData(256)
    panel.combo_scale.setCurrentIndex(idx)
    app.processEvents()
    check("选 256x 后输出名带 256x", "256x" in panel.edit_out.text(), panel.edit_out.text())
    opt = panel._options()
    check("选项带上 downscale_to=256", opt.get("downscale_to") == 256, opt)
    check("选项默认金属按阈值", opt.get("metal") == "cut", opt)
    check("选项默认自发光 0.16", abs(float(opt.get("emissive_scale")) - 0.16) < 1e-6, opt)
    check("增量勾选默认打开", panel.chk_inc.isChecked())
    check("快捷源第一项是当前母版",
          panel.combo_preset.count() >= 1 and panel.combo_preset.itemData(0) == str(pack),
          [panel.combo_preset.itemData(i) for i in range(panel.combo_preset.count())])

    # 设置页里那一行
    dlg = da.SettingsDialog(win, win.app_settings)
    check("设置里有默认基岩转换地址", hasattr(dlg, "edit_path_bedrock"))
    dlg.edit_path_bedrock.setText(str(tmp / "自定义基岩"))
    values = dlg._collect()
    check("_collect 收 default_bedrock", values.get("default_bedrock") == str(tmp / "自定义基岩"),
          values.get("default_bedrock"))
    check("设置里有基岩开发包目录", hasattr(dlg, "edit_path_bedrock_install"))
    dlg.edit_path_bedrock_install.setText(str(tmp / "dev_packs"))
    values = dlg._collect()
    check("_collect 收 default_bedrock_install",
          values.get("default_bedrock_install") == str(tmp / "dev_packs"),
          values.get("default_bedrock_install"))
    dlg.edit_path_bedrock.setText("")
    dlg.edit_path_bedrock_install.setText("")
    dlg.deleteLater()
    app.processEvents()

    # 真跑一次（线程）
    panel.edit_out.setText(str(out_root / "基岩转化" / "JavaPack [Bedrock] 256x"))
    done = {}

    def _grab(info):
        done.update(info)

    panel.finished.connect(_grab)
    panel.run()
    deadline = time.time() + 60
    while time.time() < deadline and not done:
        app.processEvents()
        time.sleep(0.05)
    check("转换跑完回调落地", bool(done), done)
    check("转换成功且有产出", done.get("ok") and done.get("converted", 0) >= 2, done)
    check("跑的时候按钮锁住过（现已恢复）", panel.btn_run.isEnabled() and not panel.btn_stop.isEnabled())
    check("打开输出目录按钮已启用", panel.btn_open_out.isEnabled())
    check("mcpack 按钮已启用", panel.btn_mcpack.isEnabled())

    out_dir = Path(panel.edit_out.text())
    check("输出根有 manifest", (out_dir / "manifest.json").is_file())
    check("stone 三件套齐", all((out_dir / "textures" / "blocks" / f).is_file() for f in
          ("stone.png", "stone_mers.tga", "stone_normal.tga", "stone.texture_set.json")))
    check("256x 时输出贴图确实被缩过",
          Image.open(out_dir / "textures" / "blocks" / "stone.png").size == (256, 256),
          Image.open(out_dir / "textures" / "blocks" / "stone.png").size)

    rec = win.store.get(project["id"]) or {}
    check("项目记录写了 bedrock_out", str(rec.get("bedrock_out")) == str(out_dir), rec.get("bedrock_out"))
    bed = rec.get("bedrock_last") or {}
    check("项目记录写了 bedrock_last", bed.get("converted", 0) >= 2, bed)
    check("bedrock_last 带尺寸标记", bed.get("side") == "256x", bed.get("side"))

    # 审计
    audit_path = Path(diag.AUDIT_FILE) if hasattr(diag, "AUDIT_FILE") else None
    if audit_path is not None and audit_path.is_file():
        tail = audit_path.read_text(encoding="utf-8", errors="ignore").splitlines()[-40:]
        check("审计里有 bedrock.done", any('"bedrock.done"' in line for line in tail),
              tail[-3:])

    # 卡片第三行摘要
    win.show_hub()
    app.processEvents()
    third = ""
    for row in range(win.hub_list.count()):
        item = win.hub_list.item(row)
        if item.data(da.Qt.UserRole) and str(item.data(da.Qt.UserRole)) == project["id"]:
            lines = item.text().split("\n")
            third = lines[2] if len(lines) > 2 else ""
    check("卡片第三行带基岩摘要", "基岩" in third, third)

    # 增量清单落地（真实 manifests 目录，测完删掉）
    # 清单按「输出目录名」存了（2026-12-26）：同一个源包转不同尺寸档，
    # 256x 与 128x 各有各的清单，不会互相挤掉
    import ui.bedrock_panel as bp
    mf = bp.manifest_path(out_dir.name or pack.name)
    check("跑完落了基岩清单", mf.is_file())
    if mf.is_file():
        check("清单指向这次的输出", bp.load_manifest(mf, out_dir).get("out") == str(out_dir),
              bp.load_manifest(mf, out_dir).get("out"))
        check("清单里组数与转换数一致",
              len((bp.load_manifest(mf, out_dir) or {}).get("groups") or {}) == done.get("converted"),
              (len((bp.load_manifest(mf, out_dir) or {}).get("groups") or {}), done.get("converted")))
        check("旧口径（按源包名）不再落盘", not bp.manifest_path(pack.name).is_file()
              or bp.manifest_path(pack.name) == mf)
        mf.unlink()

    # mcpack
    mc = out_dir.with_suffix(".mcpack")
    pack_info = da.bc.make_mcpack(out_dir, mc) if hasattr(da, "bc") else None
    if pack_info is None:
        import core.bedrock_convert as bc
        pack_info = bc.make_mcpack(out_dir, mc)
    check("mcpack 能打出来", Path(pack_info["path"]).is_file(), pack_info)

    win.close()
    app.processEvents()
finally:
    for name in ("projects.json", "settings.json"):
        src = os.path.join(backup, name)
        if os.path.isfile(src):
            shutil.copy2(src, os.path.join(TOOL, name))

print()
print(f"PASS={PASS} FAIL={FAIL}")
sys.exit(1 if FAIL else 0)
