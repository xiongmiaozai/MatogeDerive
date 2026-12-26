# -*- coding: utf-8 -*-
"""smoke30：打包成 zip + 拖拽导入 + 派生中关窗拦截。

覆盖：
- pack_export：zip 顶层就是包根（assets/ + pack.mcmeta）、中文名、跳过清单/垃圾文件、
  默认落在包目录旁边、取消后不留 .part / 半成品
- 设置项 pack_zip：默认关、能存能读、字符串也能归一到布尔
- 拖拽：zip / 包目录能接、普通文件与空目录不接；dropEvent 走同一条导入路
- 关窗拦载：派生或打包线程在跑时 _busy_running() 为真
- 动作条上有「打包成 zip」按钮且初始禁用

真实数据（projects.json / settings.json）先备份、测完还原。
跑法：python tests/smoke30_pack_and_drop.py
"""
import os
import sys
import tempfile
import time
import zipfile
from io import BytesIO
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))

FAILS = []


def check(name, cond, extra=""):
    if cond:
        print(f"  [OK] {name}")
    else:
        print(f"  [FAIL] {name} {extra}")
        FAILS.append(name)


def make_png(size=64) -> bytes:
    from PIL import Image

    buf = BytesIO()
    Image.new("RGBA", (size, size), (180, 190, 200, 255)).save(buf, format="PNG")
    return buf.getvalue()


def make_pack(root: Path) -> Path:
    """造一个最小资源包目录。"""
    (root / "assets/minecraft/textures/block").mkdir(parents=True, exist_ok=True)
    (root / "pack.mcmeta").write_text('{"pack": {"pack_format": 15}}', encoding="utf-8")
    (root / "assets/minecraft/textures/block/stone.png").write_bytes(make_png())
    (root / "assets/minecraft/textures/block/中文贴图.png").write_bytes(make_png())
    # 应该被打包跳过的东西
    (root / ".matoge_derive_manifest.json").write_text("{}", encoding="utf-8")
    (root / "Thumbs.db").write_bytes(b"junk")
    return root


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="smoke30_"))
    import core.pack_export as packo
    print("[1] 打包成 zip")
    pack_dir = make_pack(tmp / "Matoge_Hibiki 1024x")
    out = packo.export_zip(pack_dir)
    check("默认落在包目录旁边、名字=目录名", out["path"] == tmp / "Matoge_Hibiki 1024x.zip", out["path"])
    check("打包成功", out["ok"] is True, out)
    check("有文件数与耗时", out["files"] > 0 and out["seconds"] >= 0, out)
    with zipfile.ZipFile(out["path"]) as zf:
        names = zf.namelist()
        check("zip 顶层就是 pack.mcmeta（不套外层目录）", "pack.mcmeta" in names, names[:6])
        check("assets/ 在顶层", "assets/minecraft/textures/block/stone.png" in names, names[:6])
        check("中文文件名原样保留", "assets/minecraft/textures/block/中文贴图.png" in names, names[:6])
        check("中文名带 UTF-8 标志位", any(
            (i.flag_bits & 0x800) and "中文" in i.filename for i in zf.infolist()), "no flag")
        check("清单文件不进包", not any(".matoge_derive_manifest" in n for n in names), names)
        check("Thumbs.db 不进包", not any("Thumbs.db" in n for n in names), names)
        check("没有 .part 残留", not (tmp / "Matoge_Hibiki 1024x.zip.part").exists())

    print("[2] 取消与异常")
    cancelled = {}

    def stop_now() -> bool:
        cancelled["hit"] = True
        return True

    tmp_zip = tmp / "cancel.zip"
    res = packo.export_zip(pack_dir, tmp_zip, should_stop=stop_now)
    check("取消能停下", res["cancelled"] is True and not res["ok"], res)
    check("取消后不留成品 zip", not tmp_zip.exists())
    check("取消后不留 .part", not tmp_zip.with_name(tmp_zip.name + ".part").exists())
    check("空目录打包会说明原因", packo.export_zip(tmp / "空目录")["ok"] is False
          and "空" in packo.export_zip(tmp / "空目录")["error"])
    check("不存在的目录报错而不是抛异常", packo.export_zip(tmp / "没有这个")["ok"] is False)

    print("[3] 设置项 pack_zip")
    import store.settings_store as sset
    check("默认关闭", sset.DEFAULTS["pack_zip"] is False, sset.DEFAULTS["pack_zip"])
    norm = sset.SettingsStore._normalize({"pack_zip": "开"})
    check("字符串「开」也能归一到 True", norm["pack_zip"] is True, norm["pack_zip"])
    norm2 = sset.SettingsStore._normalize({})
    check("缺省时是 False", norm2["pack_zip"] is False, norm2["pack_zip"])

    print("[4] 界面：按钮与拖拽")
    import store.project_store as pstore
    real = {}
    for name in ("projects.json", "settings.json"):
        path = HERE / name
        real[name] = path.read_bytes() if path.exists() else None
    pstore.PROJECT_FILE = tmp / "projects.json"
    sset.SETTINGS_FILE = tmp / "settings.json"

    from PySide6.QtCore import QMimeData, QPointF, Qt, QUrl
    from PySide6.QtGui import QDropEvent
    from PySide6.QtWidgets import QApplication

    import derive_app

    app = QApplication.instance() or QApplication([])
    win = derive_app.MainWindow()
    try:
        check("动作条有「打包成 zip」按钮", win.btn_zip.text() == "打包成 zip", win.btn_zip.text())
        check("派生前按钮禁用", not win.btn_zip.isEnabled())
        check("窗口接受拖放", win.acceptDrops() is True)

        zip_path = tmp / "拖进来的包.zip"
        with zipfile.ZipFile(zip_path, "w") as zf:
            zf.writestr("assets/minecraft/textures/block/stone.png", make_png())
            zf.writestr("pack.mcmeta", "{}")
        check("zip 是候选", win._drop_candidate(zip_path))
        check("包目录是候选", win._drop_candidate(pack_dir))
        outer = tmp / "外层"
        outer.mkdir()
        (outer / "内层包").mkdir()
        (outer / "内层包/assets/minecraft").mkdir(parents=True)
        check("拖外层文件夹能认到里层包", win._drop_candidate(outer))
        plain = tmp / "随便.txt"
        plain.write_text("x", encoding="utf-8")
        check("普通文件不是候选", not win._drop_candidate(plain))
        empty_dir = tmp / "空夹子"
        empty_dir.mkdir()
        check("空目录不是候选", not win._drop_candidate(empty_dir))

        # dropEvent 走同一条导入路（把弹窗换成记录）
        captured = []
        win._open_zip_import = lambda p: captured.append(Path(p))
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(zip_path))])
        event = QDropEvent(QPointF(20, 20), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
        win.dropEvent(event)
        check("dropEvent 把 zip 交给导入流程", captured == [zip_path], captured)

        captured.clear()
        mime2 = QMimeData()
        mime2.setUrls([QUrl.fromLocalFile(str(plain))])
        event2 = QDropEvent(QPointF(20, 20), Qt.CopyAction, mime2, Qt.LeftButton, Qt.NoModifier)
        win.dropEvent(event2)
        check("拖普通文件不触发导入", captured == [], captured)

        print("[5] 关窗拦截判据")
        check("空闲时不算忙", win._busy_running() is False)

        class FakeThread:
            def __init__(self, running):
                self.running = running

            def isRunning(self):
                return self.running

        win.thread = FakeThread(True)
        check("派生线程在跑 → 忙", win._busy_running() is True)
        win.thread = FakeThread(False)
        win._pack_thread = FakeThread(True)
        check("打包线程在跑 → 忙", win._busy_running() is True)
        win._pack_thread = None
        win.thread = None

        print("[6] 自动打包排队：设置开着时派生收尾会排一个 zip")
        win.app_settings.set("pack_zip", True)
        made = []
        real_start = win._start_pack
        win._start_pack = lambda d, z, auto=False: made.append((Path(d), Path(z), auto))
        win._batch_stats = [{"destination": str(pack_dir)}]
        win.last_destination = str(pack_dir)
        win._auto_pack_after_run()
        check("自动打包按输出目录排了一个", made == [(pack_dir, tmp / "Matoge_Hibiki 1024x.zip", True)], made)

        print("[7] 真起一次打包线程：按钮禁用→回调恢复、zip 落地、自动模式不弹窗")
        win._start_pack = real_start
        ui_zip = tmp / "界面打的包.zip"
        win._start_pack(pack_dir, ui_zip, auto=True)
        check("打包中按钮禁用", not win.btn_zip.isEnabled() and not win.btn_run.isEnabled())
        deadline = time.time() + 30
        while time.time() < deadline and win._busy_running():
            app.processEvents()
            time.sleep(0.02)
        app.processEvents()
        check("线程收尾后按钮恢复", win.btn_zip.isEnabled() and win.btn_run.isEnabled())
        check("zip 真的生成了", ui_zip.is_file(), ui_zip)
        with zipfile.ZipFile(ui_zip) as zf:
            check("界面打出来的包结构也对", "pack.mcmeta" in zf.namelist(), zf.namelist()[:4])
        check("状态文案写了已打包", "已打包" in win.lbl_status.text(), win.lbl_status.text())
    finally:
        win.project = None
        win.thread = None
        win._pack_thread = None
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
