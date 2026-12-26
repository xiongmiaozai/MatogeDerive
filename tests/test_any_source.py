# -*- coding: utf-8 -*-
"""synth test: 任意源尺寸 → 更小目标（含伪动画、豁免前缀、小图不放大、不可放大校验）。

产物写到系统临时目录，不落在工程里；直接 python tests\\test_any_source.py 即可。
"""
import shutil
import sys
import tempfile
from pathlib import Path

from PIL import Image

TOOL_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TOOL_DIR))
import core.sync_pack_resolution as spr
base = Path(tempfile.mkdtemp(prefix="derive_test_"))
print("临时目录:", base)
src = base / "Demo_Pack 64x Test"
(src / "assets/minecraft/textures/block").mkdir(parents=True)
(src / "assets/minecraft/textures/item").mkdir(parents=True)
(src / "assets/minecraft/textures/colormap").mkdir(parents=True)
(src / "assets/minecraft/textures/particle").mkdir(parents=True)


def solid(path, size, color=(120, 90, 60, 255), mode="RGBA"):
    Image.new(mode, size, color).save(path)


# 正常方块贴图 64x64 + 通道
solid(src / "assets/minecraft/textures/block/stone.png", (64, 64))
solid(src / "assets/minecraft/textures/block/stone_n.png", (64, 64), (128, 128, 200, 180))
solid(src / "assets/minecraft/textures/block/stone_s.png", (64, 64), (110, 230, 0, 255))
# 动画竖条：帧高=宽 → 64x384（6 帧）
solid(src / "assets/minecraft/textures/block/lava.png", (64, 384))
# 可疑动画：64x200，帧比 3.125 不整除
solid(src / "assets/minecraft/textures/block/odd_strip.png", (64, 200))
# 已被目标小于或等于的小图标：16x16
solid(src / "assets/minecraft/textures/item/icon16.png", (16, 16))
# 豁免前缀：colormap / particle 不缩放
solid(src / "assets/minecraft/textures/colormap/grass.png", (256, 256))
solid(src / "assets/minecraft/textures/particle/spark.png", (128, 128))
# 非 PNG
(src / "assets/minecraft/textures/block/stone_n.mcmeta").write_text('{"animation":{}}', encoding="utf-8")
(src / "pack.mcmeta").write_text('{"pack":{"pack_format":15,"description":"src"}}', encoding="utf-8")

print("源分辨率识别:", spr.detect_source_resolution(src))

dest = base / "Demo_Pack 32x Test"
stats = spr.sync(source=src, destination=dest, max_size=32, manifest_path=base / "m32.json",
                 brand="Demo", version="0.1", version_range="1.14-26.3", pack_format=15,
                 min_format=65, max_format=97, prune=False, force=False)
print("--- 32px 结果 ---")
for k in ("new_changed", "resized_png", "preserved_png", "copied_non_png", "unchanged",
          "skipped_already_small", "suspect_animation", "oversized"):
    print(f"  {k}: {stats[k]}")

def size(p):
    with Image.open(p) as im:
        return im.size

print("  尺寸核对:")
print("   stone        ", size(dest / "assets/minecraft/textures/block/stone.png"), "期望 (32,32)")
print("   lava(6帧)    ", size(dest / "assets/minecraft/textures/block/lava.png"), "期望 (32,192)")
print("   odd_strip    ", size(dest / "assets/minecraft/textures/block/odd_strip.png"), "期望保持 (64,200)")
print("   icon16       ", size(dest / "assets/minecraft/textures/item/icon16.png"), "期望保持 (16,16)")
print("   colormap     ", size(dest / "assets/minecraft/textures/colormap/grass.png"), "期望保持 (256,256)")
print("   particle     ", size(dest / "assets/minecraft/textures/particle/spark.png"), "期望保持 (128,128)")
print("  mcmeta:", (dest / "pack.mcmeta").read_text(encoding="utf-8").replace("\n", " "))

# _s 离散通道：G 保持 230、A 保持 255
with Image.open(dest / "assets/minecraft/textures/block/stone_s.png") as im:
    px = im.convert("RGBA").getpixel((5, 5))
print("  stone_s 像素:", px, "期望 G=230, A=255")

# 增量：再跑一次应全部 unchanged
stats2 = spr.sync(source=src, destination=dest, max_size=32, manifest_path=base / "m32.json",
                  brand="Demo", version="0.1", version_range="1.14-26.3", pack_format=15,
                  min_format=65, max_format=97, prune=False, force=False)
print("--- 二次增量 ---")
print("  new_changed:", stats2["new_changed"], "unchanged:", stats2["unchanged"], "期望 0 / 全unchanged")

# 不可放大校验
print("--- 校验 ---")
for target in (64, 128):
    try:
        spr.sync(source=src, destination=base / f"bad{target}", max_size=target,
                 manifest_path=base / "bad.json", brand="Demo", version="0.1",
                 version_range="1.14", pack_format=15, min_format=65, max_format=97,
                 prune=False, force=False)
        print(f"  target={target}: 未拦截 ✗")
    except SystemExit as exc:
        print(f"  target={target}: 已拦截 → {exc}")

# 非整数比 64->24
stats3 = spr.sync(source=src, destination=base / "Demo_Pack 24x Test", max_size=24,
                  manifest_path=base / "m24.json", brand="Demo", version="0.1",
                  version_range="1.14", pack_format=15, min_format=65, max_format=97,
                  prune=False, force=False)
print("--- 非整数比 64->24 ---")
print("  ratio:", stats3["scale_ratio"], "stone:", size(base / "Demo_Pack 24x Test/assets/minecraft/textures/block/stone.png"),
      "lava:", size(base / "Demo_Pack 24x Test/assets/minecraft/textures/block/lava.png"))
print("清单结构:", list(__import__("json").loads((base / "m32.json").read_text(encoding="utf-8")).keys()))
