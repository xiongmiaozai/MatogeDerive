# -*- coding: utf-8 -*-
"""抽检真实产物：南柯一梦 1024x → 基岩 256x。"""
import json
import sys
import zipfile
from pathlib import Path

import numpy as np

TOOL = Path(r"D:\mc\光影开发\05_工具\多分辨率转化")
sys.path.insert(0, str(TOOL))
import core.bedrock_convert as bedrock_convert  # noqa: E402

out = TOOL / "项目" / "基岩转化" / "南柯一梦1024ultra-1.20.1-ZekoH2026.12.10 [Bedrock] 256x"
tex = out / "textures" / "blocks"

print("== 产物清单")
ts = list(out.rglob("*.texture_set.json"))
mers = list(out.rglob("*_mers.tga"))
norm = list(out.rglob("*_normal.tga"))
color = [p for p in out.rglob("*") if p.suffix.lower() in (".png", ".tga") and not p.stem.endswith(("_mers", "_normal"))]
print("texture_set", len(ts), "| mers", len(mers), "| normal", len(norm), "| 基色", len(color))
print("manifest capabilities", json.loads((out / "manifest.json").read_text(encoding="utf-8"))["capabilities"])

print("\n== 逐通道抽检")
for name in ("iron_block", "stone", "planks_oak", "grass_block_side", "glass"):
    mp = tex / f"{name}_mers.tga"
    cp = tex / f"{name}.png"
    if not mp.exists():
        print(f"{name}: 缺 mers")
        continue
    arr = np.asarray(bc.decode_tga(mp.read_bytes()))
    size = bc.decode_tga(mp.read_bytes()).size
    m, e, r, s = (arr[..., i] for i in range(4))
    line = (f"{name:18s} {size[0]}x{size[1]} "
            f"金属 均值{m.mean():5.1f} 占比{(m > 127).mean() * 100:5.1f}% | "
            f"发光 max{int(e.max()):3d} 均值{e.mean():4.1f} | "
            f"粗糙 均值{r.mean():5.1f} 范围{int(r.min())}~{int(r.max())} | "
            f"SSS max{int(s.max()):3d}")
    print(line)
    if cp.exists():
        from PIL import Image
        print(f"{'':18s} 基色 {Image.open(cp).size}")

print("\n== 法线抽检（B 应接近 255，G 围绕 128）")
for name in ("stone", "planks_oak"):
    np_ = tex / f"{name}_normal.tga"
    if not np_.exists():
        continue
    a = np.asarray(bc.decode_tga(np_.read_bytes())).astype(float)
    print(f"{name:12s} R{r'':0}均值{a[..., 0].mean():5.1f} G均值{a[..., 1].mean():5.1f} "
          f"B(Z)均值{a[..., 2].mean():5.1f} A均值{a[..., 3].mean():5.1f}")

print("\n== texture_set 抽样")
sample = json.loads((tex / "stone.texture_set.json").read_text(encoding="utf-8"))
print(json.dumps(sample, ensure_ascii=False))

print("\n== mcpack 重打（正确文件名）")
old = TOOL / "项目" / "基岩转化" / "南柯一梦1024ultra-1.20.1-ZekoH2026.12.mcpack"
if old.exists():
    old.unlink()
    print("删掉旧文件名", old.name)
pack = bc.make_mcpack(out, Path(str(out) + ".mcpack"))
print("新 mcpack", pack["path"].name, round(pack["bytes"] / 1048576, 1), "MB", pack["files"], "个文件")
with zipfile.ZipFile(pack["path"]) as zf:
    names = zf.namelist()
    print("顶层条目样例", names[:4])
    print("有 manifest.json", "manifest.json" in names, "| 有 pack_icon.png", "pack_icon.png" in names)
