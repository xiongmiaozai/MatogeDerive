# -*- coding: utf-8 -*-
"""smoke34 —— manifest 版本自增、产物自检、装到基岩开发目录。

不建 MainWindow（那会碰真实 projects.json），只起一个裸 BedrockPanel +
临时 SettingsStore。
"""
import json
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, r"D:\mc\光影开发\05_工具\多分辨率转化")

from PIL import Image  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

app = QApplication.instance() or QApplication(sys.argv)

import ui.bedrock_panel as bp  # noqa: E402
import core.bedrock_verify as bv  # noqa: E402
import store.settings_store as sset  # noqa: E402

PASS = FAIL = 0


def check(name, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"PASS {name}")
    else:
        FAIL += 1
        print(f"FAIL {name}  {detail}")


def solid(size, rgba):
    return Image.new("RGBA", size, rgba)


tmp = Path(tempfile.mkdtemp(prefix="smoke34_"))
src = tmp / "JavaPack"
tex = src / "assets" / "minecraft" / "textures" / "block"
tex.mkdir(parents=True)
for name, rgba in (("stone", (120, 120, 120, 255)), ("planks_oak", (150, 110, 70, 255)),
                   ("iron_block", (205, 205, 215, 255)), ("glass", (200, 230, 240, 255))):
    solid((64, 64), rgba).save(tex / f"{name}.png")
    solid((64, 64), (200, 120, 30, 255)).save(tex / f"{name}_s.png")
    solid((64, 64), (128, 128, 128, 200)).save(tex / f"{name}_n.png")

out_root = tmp / "out"
out_dir = out_root / "JavaPack [Bedrock] 64x"

settings = sset.SettingsStore(tmp / "settings.json")
panel = bp.BedrockPanel(settings=settings)
panel.set_source(str(src))
panel.set_home(str(out_root))
panel.edit_out.setText(str(out_dir))
panel.combo_scale.setCurrentIndex(panel.combo_scale.findData(64))

check("默认自动自检勾选", panel.chk_verify.isChecked())
check("自检按钮初始不可用", not panel.btn_verify.isEnabled())
check("装到基岩按钮存在", panel.btn_install.text() == "装到基岩")


def run_once(wait=90):
    done = {}
    panel.finished.connect(lambda info: done.update(info))
    panel.run()
    deadline = time.time() + wait
    while time.time() < deadline and not done:
        app.processEvents()
        time.sleep(0.05)
    return done


done = run_once()
check("转换成功", done.get("ok"), done.get("failures"))
check("转换后自检按钮可用", panel.btn_verify.isEnabled())
check("转换后装包按钮可用", panel.btn_install.isEnabled())

# ---- manifest 版本自增
mf_json = out_dir / "manifest.json"
v1 = json.loads(mf_json.read_text(encoding="utf-8"))
uuid1 = v1["header"]["uuid"]
check("首轮版本 1.0.0", v1["header"]["version"] == [1, 0, 0], v1["header"]["version"])
check("模块版本与 header 一致", v1["modules"][0]["version"] == v1["header"]["version"])
check("带 capabilities pbr", "pbr" in v1["capabilities"])

done = run_once()
time.sleep(0.4)
app.processEvents()
v2 = json.loads(mf_json.read_text(encoding="utf-8"))
check("二轮 patch 自增到 1", v2["header"]["version"] == [1, 0, 1], v2["header"]["version"])
check("uuid 保持稳定", v2["header"]["uuid"] == uuid1, (uuid1, v2["header"]["uuid"]))

# ---- 自检（好包）
ok = panel.verify_now()
res = panel._last_verify
check("自检返回通过", ok is True)
check("自检记录了 fail/warn 计数", "fails" in res and "warns" in res, res.get("counts"))
check("自检建议里没有 ✗", not [i for i in res["issues"] if i["level"] == "fail"], res["issues"])
check("状态标签写明自检", "自检" in panel.lbl_state.text(), panel.lbl_state.text())

# ---- 自检（坏包）
bad = tmp / "bad" / "缺文件包"
bad.mkdir(parents=True)
(bad / "manifest.json").write_text(json.dumps(
    {"format_version": 2, "header": {"version": [1, 0, 1]},
     "modules": [], "capabilities": ["pbr"]}), encoding="utf-8")
tb = bad / "textures"
tb.mkdir()
solid((64, 64), (120, 120, 120, 255)).save(tb / "stone.png")
solid((64, 64), (0, 0, 0, 255)).save(tb / "stone_mers.tga")
(tb / "stone.texture_set.json").write_text(json.dumps({
    "format_version": "1.21.30",
    "minecraft:texture_set": {"color": "stone",
                              "metalness_emissive_roughness_subsurface": "stone_mers",
                              "normal": "stone_normal"}}), encoding="utf-8")
r = bv.verify_pack(bad)
codes = {i["code"] for i in r["issues"]}
check("坏包自检不通过", r["ok"] is False)
check("报出缺 normal 文件", "missing_texture" in codes, codes)
check("报文可读", any("stone_normal" in line for line in bv.report_lines(r)))

# 尺寸不一致
bad2 = tmp / "bad" / "尺寸不符"
import shutil  # noqa: E402
shutil.copytree(bad, bad2)
import numpy as np  # noqa: E402
import core.bedrock_convert as bc  # noqa: E402
# TGA 必须用引擎自己的编码器写（PIL 写的不保证 BGRA + 左下原点）
(bad2 / "textures" / "stone_normal.tga").write_bytes(
    bc.encode_tga(np.full((64, 64, 4), 128, dtype=np.uint8)))
# 基色是 64x64，MERS 故意给 32x32
(bad2 / "textures" / "stone_mers.tga").write_bytes(
    bc.encode_tga(np.full((32, 32, 4), 200, dtype=np.uint8)))
r2 = bv.verify_pack(bad2)
check("尺寸不符被抓到", any(i["code"] == "size_mismatch" for i in r2["issues"]),
      [i["code"] for i in r2["issues"]])

# manifest 缺 pbr
bad3 = tmp / "bad" / "无pbr"
shutil.copytree(out_dir, bad3)
m3 = json.loads((bad3 / "manifest.json").read_text(encoding="utf-8"))
m3.pop("capabilities")
(bad3 / "manifest.json").write_text(json.dumps(m3), encoding="utf-8")
r3 = bv.verify_pack(bad3)
check("缺 pbr 能力被抓到", any(i["code"] == "no_pbr_cap" for i in r3["issues"]),
      [i["code"] for i in r3["issues"]])

# ---- 装到基岩开发目录
dst = tmp / "development_resource_packs"
dst.mkdir()
stale = dst / out_dir.name / "旧文件.txt"
stale.parent.mkdir(parents=True)
stale.write_text("上一版残留", encoding="utf-8")
settings.set("default_bedrock_install", str(dst))
panel.install_to_bedrock()
app.processEvents()
installed = dst / out_dir.name
check("装出了同名目录", installed.is_dir())
check("装过去的是新包（manifest 在）", (installed / "manifest.json").is_file())
check("旧残留被清掉", not stale.exists())
check("settings 记下了开发包目录", settings.get("default_bedrock_install") == str(dst),
      settings.get("default_bedrock_install"))
check("贴图也过去了", (installed / "textures" / "blocks" / "stone.png").is_file())

print()
print(f"PASS={PASS} FAIL={FAIL}")
sys.exit(1 if FAIL else 0)
