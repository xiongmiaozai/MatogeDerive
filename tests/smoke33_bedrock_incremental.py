# -*- coding: utf-8 -*-
"""smoke33 —— 基岩转换的增量能力。

覆盖：
- 首次全转，清单记下每组源指纹
- 二次同选项：全部命中「未变」，不再重写产物（按 mtime 判）
- 改一张源图 → 只有那一组重转
- 删掉某组产物 → 那一组重转
- 换算选项变了 → 清单作废，整包重转
- 清单文件：路径清洗、输出目录换了不复用、原子写不留 .tmp
"""
import sys
import tempfile
import time
from pathlib import Path

from PIL import Image

TOOL = Path(r"D:\mc\光影开发\05_工具\多分辨率转化")
sys.path.insert(0, str(TOOL))

import core.bedrock_convert as bc  # noqa: E402
import ui.bedrock_panel as bp  # noqa: E402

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


def make_pack(root: Path) -> Path:
    tex = root / "assets" / "minecraft" / "textures" / "block"
    tex.mkdir(parents=True)
    for name, rgba in (
        ("stone", (120, 120, 120, 255)),
        ("oak_log", (90, 60, 30, 255)),
        ("iron_block", (200, 200, 210, 255)),
        ("dirt", (110, 80, 50, 255)),
        ("sand", (220, 210, 160, 255)),
    ):
        solid((64, 64), rgba).save(tex / f"{name}.png")
        solid((64, 64), (200, 120, 30, 255)).save(tex / f"{name}_s.png")
        solid((64, 64), (128, 128, 128, 200)).save(tex / f"{name}_n.png")
    return root


tmp = Path(tempfile.mkdtemp(prefix="smoke33_"))
src = make_pack(tmp / "JavaPack")
out = tmp / "BedrockPack"
opt = {"metal": "cut", "emissive_scale": 0.16, "sss": True, "normal": True, "flip_y": False}

print("[1] 首次全转")
manifest: dict = {}
t0 = time.time()
info = bc.convert_pack(src, out, pack_name="增量测", options=opt, manifest=manifest)
first_elapsed = time.time() - t0
check("首次 ok", info["ok"], info["failures"])
check("首次全转（无未变）", info["unchanged"] == 0, info["unchanged"])
check("首次 converted = 5", info["converted"] == 5, info["converted"])
check("清单记下 5 组", len(manifest.get("groups") or {}) == 5, len(manifest.get("groups") or {}))
check("清单记了选项", manifest.get("option", {}).get("downscale_to") == 0, manifest.get("option"))
one = manifest["groups"].get("block/stone") or {}
check("条目带源指纹", len(one.get("src") or []) == 3, one.get("src"))

print("[2] 二次同选项：全命中未变")
mers_mtime = (out / "textures" / "blocks" / "stone_mers.tga").stat().st_mtime_ns
time.sleep(0.01)
t0 = time.time()
info2 = bc.convert_pack(src, out, pack_name="增量测", options=opt, manifest=manifest)
second_elapsed = time.time() - t0
check("二次标记为增量", info2["incremental"] is True)
check("二次 5 组全未变", info2["unchanged"] == 5, info2["unchanged"])
check("二次没有再写文件", (out / "textures" / "blocks" / "stone_mers.tga").stat().st_mtime_ns == mers_mtime)
check("二次比首次快", second_elapsed < first_elapsed,
      f"first={first_elapsed:.3f}s second={second_elapsed:.3f}s")

print("[3] 改一张源图 → 只重转那一组")
time.sleep(0.02)
solid((64, 64), (10, 240, 10, 255)).save(src / "assets" / "minecraft" / "textures" / "block" / "dirt.png")
info3 = bc.convert_pack(src, out, pack_name="增量测", options=opt, manifest=manifest)
check("改一张后 4 组未变", info3["unchanged"] == 4, info3["unchanged"])
check("清单只剩 5 组（未增量丢失）", len(manifest.get("groups") or {}) == 5, len(manifest.get("groups") or {}))
check("改过的那组重新写了", (out / "textures" / "blocks" / "dirt_mers.tga").is_file())

print("[4] 删掉产物 → 该组重转")
(out / "textures" / "blocks" / "sand_mers.tga").unlink()
info4 = bc.convert_pack(src, out, pack_name="增量测", options=opt, manifest=manifest)
check("缺产物时重转该组", info4["unchanged"] == 4, info4["unchanged"])
check("产物补回来了", (out / "textures" / "blocks" / "sand_mers.tga").is_file())

print("[5] 换选项 → 清单作废，整包重转")
opt2 = dict(opt)
opt2["downscale_to"] = 32
info5 = bc.convert_pack(src, out, pack_name="增量测", options=opt2, manifest=manifest)
check("换尺寸不算增量", info5["incremental"] is False)
check("换尺寸后 0 未变", info5["unchanged"] == 0, info5["unchanged"])
check("贴图缩到 32", Image.open(out / "textures" / "blocks" / "stone.png").size == (32, 32),
      Image.open(out / "textures" / "blocks" / "stone.png").size)

print("[6] 清单文件")
p1 = bp.manifest_path("南柯一梦1024ultra-1.20.1-ZekoH2026.12.10")
check("路径无非法字符", all(c not in p1.name for c in '\\/:*?"<>|'), p1.name)
check("后缀是 .bedrock.json", p1.name.endswith(".bedrock.json"), p1.name)
p2 = bp.manifest_path("a/b:c")
check("非法字符被清洗", p2.name == "a_b_c.bedrock.json", p2.name)

mf = tmp / "清单" / "x.bedrock.json"
bp.save_manifest(mf, {"out": str(out), "groups": {"a": 1}})
check("清单写盘", mf.is_file())
check("不留 .tmp", not mf.with_suffix(mf.suffix + ".tmp").exists())
check("同输出目录能读回", bp.load_manifest(mf, out).get("groups") == {"a": 1})
check("换输出目录不复用", bp.load_manifest(mf, tmp / "别的目录") == {})
mf.write_text("{坏的", encoding="utf-8")
check("坏清单不炸", bp.load_manifest(mf, out) == {})

print()
print(f"PASS={PASS} FAIL={FAIL}")
sys.exit(1 if FAIL else 0)
