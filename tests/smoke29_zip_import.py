# -*- coding: utf-8 -*-
"""smoke29：zip 导入资源包。

覆盖：
- detect_pack_root：根目录直接是包 / 套一层 / 套两层 / 不是包
- 解压两条路径：本机 Bandizip 命令行、回退 zipfile（强制禁用 Bandizip）
- 路径穿越条目被拒绝
- 导入对话框：默认目录、引擎说明、进度控件
- 端到端：解压出来的包根直接建成项目，项目文件夹 = 导入目录

真实数据（projects.json / settings.json）先备份、测完还原。

跑法：python tests/smoke29_zip_import.py
"""
import os
import sys
import tempfile
import zipfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))

import core.pack_import as packi  # noqa: E402

FAILS = []


def check(name, cond, extra=""):
    if cond:
        print(f"  [OK] {name}")
    else:
        print(f"  [FAIL] {name} {extra}")
        FAILS.append(name)


def make_zip(path: Path, prefix: str = "", payload: dict | None = None, png_size: int = 1024) -> Path:
    """造一个资源包 zip：带 pack.mcmeta + 一张真 PNG（分辨率能被引擎认出来）。"""
    from io import BytesIO

    from PIL import Image

    buf = BytesIO()
    Image.new("RGBA", (png_size, png_size), (200, 200, 200, 255)).save(buf, format="PNG")
    png_bytes = buf.getvalue()
    if payload is None:
        payload = {
            "pack.mcmeta": '{"pack": {"pack_format": 15}}',
            "assets/minecraft/textures/block/stone.png": png_bytes,
            "assets/minecraft/textures/中文贴图.png": png_bytes,
        }
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        for rel, content in payload.items():
            zf.writestr(prefix + rel, content)
    return path


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="smoke29_"))
    print("Bandizip:", packi.find_bandizip())

    print("[1] 找包根")
    flat = tmp / "flat"
    packi.extract(make_zip(tmp / "flat.zip"), flat)
    check("根目录直接是包", packi.detect_pack_root(flat) == flat, packi.detect_pack_root(flat))

    one = tmp / "one"
    packi.extract(make_zip(tmp / "one.zip", prefix="Matoge_Hibiki 1024x/"), one)
    root = packi.detect_pack_root(one)
    check("套一层同名目录", root is not None and root.name == "Matoge_Hibiki 1024x", root)

    two = tmp / "two"
    packi.extract(make_zip(tmp / "two.zip", prefix="包/包/"), two)
    root2 = packi.detect_pack_root(two)
    check("套两层也认", root2 is not None and root2.name == "包", root2)

    empty = tmp / "empty"
    packi.extract(make_zip(tmp / "empty.zip", payload={"readme.txt": "hi"}), empty)
    check("不是资源包 → None", packi.detect_pack_root(empty) is None)
    print("[2] 解压两条路径")
    a = tmp / "by_bz"
    info = packi.extract(tmp / "flat.zip", a)
    check("解压成功", info["ok"] is True, info)
    check("用了 Bandizip（本机装了）", info["tool"] == "Bandizip", info["tool"])
    check("中文文件名解出来了", (a / "assets/minecraft/textures/中文贴图.png").is_file())

    real_find = packi.find_bandizip
    packi.find_bandizip = lambda: None  # 强制走 zipfile 回退
    try:
        b = tmp / "by_py"
        info2 = packi.extract(tmp / "flat.zip", b)
        check("回退 zipfile 也能解压", info2["ok"] and info2["tool"] == "zipfile", info2)
        check("回退路径中文名也对", (b / "assets/minecraft/textures/中文贴图.png").is_file())
    finally:
        packi.find_bandizip = real_find

    print("[3] 路径穿越防护")
    evil = tmp / "evil.zip"
    with zipfile.ZipFile(evil, "w") as zf:
        zf.writestr("../evil.txt", "bad")
    try:
        packi._extract_zipfile(evil, tmp / "evil_out")
        check("穿越条目被拒绝", False, "没有抛异常")
    except ValueError as exc:
        check("穿越条目被拒绝", "越界" in str(exc), str(exc))
    check("没写到目录外面", not (tmp / "evil.txt").exists())

    print("[4] 导入对话框")
    from PySide6.QtWidgets import QApplication
    import ui.zip_import_dialog as zid
    app = QApplication.instance() or QApplication([])
    zpath = tmp / "dialog.zip"
    make_zip(zpath)
    dlg = zid.ZipImportDialog(
        None,
        zpath,
        packi.default_project_dir(zpath, tmp),
        source_hint="默认保存地址（跟随软件目录：D:/soft/项目）",
        has_default_root=True,
    )
    check("默认导入目录 = 导入根\\源包\\zip 名", Path(dlg.edit_dir.text()) == tmp / "源包" / "dialog", dlg.edit_dir.text())
    check("引擎说明提到 Bandizip", "Bandizip" in dlg.lbl_engine.text(), dlg.lbl_engine.text())
    check("zip 路径只读显示", dlg.edit_zip.isReadOnly() and dlg.edit_zip.text() == str(zpath))
    check("默认保存地址总是有落脚点（跟随软件目录）→「记住」不勾", not dlg.chk_remember.isChecked())
    dlg0 = zid.ZipImportDialog(None, zpath, packi.default_project_dir(zpath, tmp), has_default_root=False)
    check("显式说没有默认地址 →「记住」默认勾上", dlg0.chk_remember.isChecked())
    dlg0.close()
    dlg0.deleteLater()
    check("import_target 反映界面值", dlg.import_target() == tmp / "源包" / "dialog", dlg.import_target())
    dlg.close()
    dlg.deleteLater()
    app.processEvents()

    dlg2 = zid.ZipImportDialog(
        None, zpath, tmp / "根X" / "dialog", source_hint="设置 → 保存位置 → 默认保存地址（根X）"
    )
    check("已设默认地址时「记住」不勾", not dlg2.chk_remember.isChecked())
    check("来源写进说明行", "默认保存地址" in dlg2.lbl_engine.text(), dlg2.lbl_engine.text())
    dlg2.close()
    dlg2.deleteLater()
    app.processEvents()

    print("[5] 端到端：解压 + 建项目")
    import store.project_store as pstore
    import store.settings_store as sset
    real = {}
    for name in ("projects.json", "settings.json"):
        path = HERE / name
        real[name] = path.read_bytes() if path.exists() else None
    pstore.PROJECT_FILE = tmp / "projects.json"
    sset.SETTINGS_FILE = tmp / "settings.json"
    import derive_app

    win = derive_app.MainWindow()
    try:
        src_zip = tmp / "Matoge_Hibiki 1024x Dev 1.2.zip"
        make_zip(src_zip, prefix="Matoge_Hibiki 1024x Dev 1.2/")
        info3 = packi.import_zip(src_zip, tmp / "源包" / "导入项目")
        check(
            "zip 内套的同名目录被提平，包根 = 导入目录",
            info3["ok"] and Path(info3["pack_root"]) == tmp / "源包" / "导入项目",
            info3,
        )
        win._create_project_from_dir(Path(info3["pack_root"]), folder=Path(info3["project_dir"]))
        project = win.project or {}
        check("项目已建", bool(project.get("id")), project)
        check("源包指向解出来的包根", project.get("source") == str(info3["pack_root"]), project.get("source"))
        check("项目文件夹 = 导入目录", project.get("folder") == str(tmp / "源包" / "导入项目"), project.get("folder"))
        check("识别出分辨率=1024", project.get("source_resolution") == 1024, project.get("source_resolution"))
        check("按钮在（ZIP 导入入口）", hasattr(win, "btn_import_zip") and win.btn_import_zip.text() == "ZIP")
        # 「记住为默认保存地址」：取「导入到」的上一级
        win._remember_import_root(tmp / "根Y" / "某包")
        check("记住默认地址 = 导入目录的上一级", win.app_settings.get("default_project_root") == str(tmp / "根Y"), win.app_settings.get("default_project_root"))
        win._remember_import_root(tmp / "根Z" / "源包" / "某包")
        check("导入目录形如 根\\源包\\包 → 记住的是「源包」的上一层", win.app_settings.get("default_project_root") == str(tmp / "根Z"), win.app_settings.get("default_project_root"))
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
