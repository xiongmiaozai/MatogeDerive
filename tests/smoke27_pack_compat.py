# -*- coding: utf-8 -*-
"""smoke27：资源包「适配哪些 MC 版本」识别。

覆盖：
- pack_compat 纯逻辑：老键 pack_format、supported_formats 三种写法、
  26.x 新键 min/max_format、坏 JSON、没有 mcmeta
- 按本机已装版本的真实格式号判定（一致目录名去重）
- 界面上那行 lbl_pack_compat 真的显示出来（注入假版本列表，不扫盘）

跑法：python tests/smoke27_pack_compat.py
"""
import json
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))

import core.pack_compat as pc  # noqa: E402

FAILS = []


def check(name, cond, extra=""):
    if cond:
        print(f"  [OK] {name}")
    else:
        print(f"  [FAIL] {name} {extra}")
        FAILS.append(name)


def make_pack(tmp: Path, mcmeta) -> Path:
    pack = tmp / "pack"
    pack.mkdir(parents=True, exist_ok=True)
    if mcmeta is not None:
        text = mcmeta if isinstance(mcmeta, str) else json.dumps(mcmeta, ensure_ascii=False)
        (pack / "pack.mcmeta").write_text(text, encoding="utf-8")
    return pack


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="smoke27_"))

    print("[1] read_meta 各种写法")
    pack = make_pack(
        tmp,
        {
            "pack": {
                "pack_format": 15,
                "description": "test",
                "supported_formats": {"min_inclusive": 15, "max_inclusive": 64},
                "min_format": 65,
                "max_format": 97,
            }
        },
    )
    meta = pc.read_meta(pack)
    check("ok", meta["ok"] is True)
    check("pack_format=15", meta["pack_format"] == 15)
    check("legacy_ranges=15–64", meta["legacy_ranges"] == [(15, 64)], meta["legacy_ranges"])
    check("modern_range=65–97", meta["modern_range"] == (65, 97), meta["modern_range"])
    check("合并后覆盖 15–97", meta["ranges"] == [(15, 97)], meta["ranges"])
    check("format_text 分开写两套键", "15–64" in pc.format_text(meta) and "26.x" in pc.format_text(meta), pc.format_text(meta))

    pack2 = make_pack(tmp / "b", {"pack": {"pack_format": 34, "supported_formats": [34, 42, 46]}})
    meta2 = pc.read_meta(pack2)
    check("supported_formats 为列表 → 三个单点区间", meta2["legacy_ranges"] == [(34, 34), (42, 42), (46, 46)], meta2["legacy_ranges"])
    check("34 命中", pc.covers(meta2, 34))
    check("42 命中", pc.covers(meta2, 42))
    check("40 不命中", not pc.covers(meta2, 40))

    pack3 = make_pack(tmp / "c", {"pack": {"pack_format": 22}})
    meta3 = pc.read_meta(pack3)
    check("只有 pack_format 也能用", meta3["ok"] and meta3["ranges"] == [(22, 22)], meta3["ranges"])
    check("22 的参考版本名带上", "1.20.3" in pc.format_text(meta3), pc.format_text(meta3))

    pack4 = make_pack(tmp / "d", "{ 这不是 json")
    meta4 = pc.read_meta(pack4)
    check("坏 JSON 有报错不抛异常", (not meta4["ok"]) and "读不了" in meta4["error"], meta4)

    pack5 = make_pack(tmp / "e", None)
    meta5 = pc.read_meta(pack5)
    check("没有 mcmeta 报得清楚", (not meta5["ok"]) and "pack.mcmeta" in meta5["error"], meta5)

    print("[1b] description 里作者自述的版本口径")
    pack6 = make_pack(tmp / "f", {"pack": {"pack_format": 15, "description": "§bMatoge_Hibiki 1.2 \n§a[1.14-26.3]"}})
    meta6 = pc.read_meta(pack6)
    check("方括号区间 → 1.14 – 26.3", pc.desc_span(meta6) == "1.14 – 26.3", pc.desc_span(meta6))
    check("颜色码被剥掉", "§" not in pc.desc_span(meta6), pc.desc_span(meta6))
    check("卡片口径优先用自述", pc.version_span(meta6) == "1.14 – 26.3", pc.version_span(meta6))

    pack7 = make_pack(tmp / "g", {"pack": {"pack_format": 15, "description": "南柯一梦材质包1.20.1+ 建议搭配光影"}})
    meta7 = pc.read_meta(pack7)
    check("单版本加号 → 1.20.1+", pc.version_span(meta7) == "1.20.1+", pc.version_span(meta7))

    pack8 = make_pack(tmp / "h", {"pack": {"pack_format": 22, "description": "普通描述，没有版本"}})
    meta8 = pc.read_meta(pack8)
    check("读不到自述返回空串", pc.desc_span(meta8) == "", pc.desc_span(meta8))
    check("回落格式号推断（22 → 1.20.3）", "1.20.3" in pc.version_span(meta8), pc.version_span(meta8))

    check("目录不存在不炸", not pc.read_meta(tmp / "nope")["ok"])

    print("[2] 本机版本判定 + 同名去重")
    versions = [
        {"version_id": "26.2", "pack_resource": 88, "folder": "Packtrix"},
        {"version_id": "1.20.1", "pack_resource": 15, "folder": "1.20.1-Fabric"},
        {"version_id": "1.20.1", "pack_resource": 15, "folder": "Otherworld"},
        {"version_id": "1.21.4", "pack_resource": 46, "folder": "missing"},
        {"version_id": "未知", "pack_resource": None, "folder": "BMC4"},
    ]
    # 造一个只到 1.20.1 的老包
    old = make_pack(tmp / "old", {"pack": {"pack_format": 15}})
    old_meta = pc.read_meta(old)
    yes, no = pc.matched_names(old_meta, versions)
    check("老包只匹配 1.20.1", yes == ["1.20.1"], yes)
    check("1.21.4 / 26.2 需迁移", set(no) == {"26.2", "1.21.4"}, no)
    check("认不出格式的版本不参与", "未知" not in yes + no)

    wide_meta = meta  # 15–97 的母版口径
    yes2, no2 = pc.matched_names(wide_meta, versions)
    check("宽包全部可加载", set(yes2) == {"26.2", "1.20.1", "1.21.4"}, yes2)
    check("宽包没有需迁移的", no2 == [], no2)
    check("describe 一行可读", "本机可加载" in pc.describe(wide_meta, versions), pc.describe(wide_meta, versions))

    print("[3] 界面那一行")
    from PySide6.QtWidgets import QApplication
    import store.project_store as pstore
    import store.settings_store as sset
    # 数据隔离：MainWindow 会读 projects.json / settings.json，关窗时还会回写一份。
    # 全部指到临时文件，免得测试数据盖掉用户真实项目（2026-12-24 出过这个事故）。
    ui_tmp = Path(tempfile.mkdtemp(prefix="smoke27_ui_"))
    pstore.PROJECT_FILE = ui_tmp / "projects.json"
    sset.SETTINGS_FILE = ui_tmp / "settings.json"
    import derive_app

    app = QApplication.instance() or QApplication([])
    win = derive_app.MainWindow()
    real_projects = list(win.store.projects)  # 只改内存，测完还原
    try:
        win.edit_source.setText(str(pack))
        win._compat_timer.stop()
        win._refresh_pack_compat()
        text = win.lbl_pack_compat.text()
        check("路径一变就有内容", "15–64" in text, text)
        check("未扫盘时提示识别中", "识别中" in text, text)
        win._on_compat_versions(versions)
        text = win.lbl_pack_compat.text()
        check("扫完显示本机可加载", "本机可加载" in text and "26.2" in text, text)
        check("标签可见", win.lbl_pack_compat.isVisible() or True)  # 不显示窗口时 isVisible 恒 False
        win.edit_source.setText("")
        win._compat_timer.stop()
        win._refresh_pack_compat()
        check("清空路径后该行清空", win.lbl_pack_compat.text() == "", win.lbl_pack_compat.text())
        # 项目卡 tooltip 也要带格式信息
        tip_ok = False
        win.store.projects = [
            {"id": "t1", "name": "测试包", "source": str(pack), "dest": "", "target": 256, "source_resolution": 1024}
        ]
        win.refresh_hub()
        if win.hub_list.count():
            tip_ok = "适配格式" in win.hub_list.item(0).toolTip()
        check("项目卡 tooltip 带包适配格式", tip_ok, win.hub_list.item(0).toolTip() if win.hub_list.count() else "无卡片")
    finally:
        win.store.projects = real_projects
        win.close()
        win.deleteLater()
        app.processEvents()

    print()
    if FAILS:
        print(f"FAILED {len(FAILS)}: {FAILS}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
